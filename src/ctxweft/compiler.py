"""Budget-aware Compiler：硬约束优先 → 贪心分配 → Prompt + Manifest。

流程：过滤（expired / superseded / quarantined，Manifest dropped 留痕）
→ 排序（pinned + priority + 类型顺序，稳定排序保持事件顺序）
→ 贪心分配（pinned 阶梯 L0→L3 指针；非 pinned 从期望层级逐级降）
→ 输出 messages + Manifest（goal / hash，落库）。

pinned 溢出三态：L0 放得下 → 原文；放不下 → 结构化 + handle（L3 指针）；
仍放不下 → pinned_overflow=True，编译失败（result.ok=False）。
"""

from __future__ import annotations

from ctxweft.folder import Folder, handle_for
from ctxweft.policy import Policy
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.units import (
    ContextUnit,
    DroppedEntry,
    FoldLevel,
    Manifest,
    ManifestEntry,
    UnitStatus,
    UnitType,
)

_TYPE_RANK: dict[UnitType, int] = {
    UnitType.CONSTRAINT: 0,
    UnitType.USER_CORRECTION: 0,
    UnitType.DECISION: 1,
    UnitType.OPEN_QUESTION: 2,
    UnitType.PLAN: 3,
    UnitType.NEGATIVE_RESULT: 4,
    UnitType.EVIDENCE: 5,
    UnitType.TURN: 6,
    UnitType.TOOL_RESULT: 7,
}

_LADDER: list[FoldLevel] = [FoldLevel.L0, FoldLevel.L1, FoldLevel.L2, FoldLevel.LQ, FoldLevel.L3]
_PINNED_LADDER: list[FoldLevel] = [FoldLevel.L0, FoldLevel.L3]


class CompileResult:
    """编译产物：给模型的消息块 + Manifest。"""

    def __init__(self, messages: list[str], manifest: Manifest) -> None:
        self.messages = messages
        self.manifest = manifest

    @property
    def tokens(self) -> int:
        return self.manifest.used_tokens

    @property
    def ok(self) -> bool:
        return not self.manifest.pinned_overflow


class Compiler:
    """预算编译。"""

    def __init__(self, store: Store, folder: Folder, policy: Policy | None = None) -> None:
        self.store = store
        self.folder = folder
        self.policy = policy or Policy()

    def compile(self, run_id: str, goal: str, budget_tokens: int) -> CompileResult:
        units = self.store.list_units(run_id)
        dropped: list[DroppedEntry] = []
        ordered: list[ContextUnit] = []
        for u in units:
            if u.status is UnitStatus.QUARANTINED:
                dropped.append(DroppedEntry(unit_id=u.id, reason="quarantined"))
            elif u.status is UnitStatus.SUPERSEDED:
                dropped.append(DroppedEntry(unit_id=u.id, reason="superseded"))
            elif not u.is_valid_at():
                dropped.append(DroppedEntry(unit_id=u.id, reason="expired"))
            else:
                ordered.append(u)
        ordered.sort(
            key=lambda u: (
                not self._pinned(u),
                -u.priority,
                _TYPE_RANK.get(u.type, 99),
            )
        )

        entries: list[ManifestEntry] = []
        remaining = budget_tokens
        pinned_overflow = False

        for pos, u in enumerate(ordered):
            ladder = _PINNED_LADDER if self._pinned(u) else _LADDER[_LADDER.index(self._want(u)) :]
            placed = False
            for level in ladder:
                cost = self._cost(u, level)
                if cost is None:
                    continue
                if cost <= remaining:
                    entries.append(
                        ManifestEntry(
                            unit_id=u.id,
                            level=level,
                            tokens=cost,
                            reason=self._reason(u, level),
                        )
                    )
                    remaining -= cost
                    placed = True
                    break
            if placed:
                continue
            if self._pinned(u):
                dropped.append(DroppedEntry(unit_id=u.id, reason="pinned cannot fit"))
                pinned_overflow = True
                # 编译失败：剩余 unit 同样留痕，保证 Manifest 可解释
                for rest in ordered[pos + 1 :]:
                    dropped.append(
                        DroppedEntry(unit_id=rest.id, reason="not processed: pinned overflow")
                    )
                break  # 编译失败：pinned 放不下即停止
            dropped.append(DroppedEntry(unit_id=u.id, reason="budget"))

        messages = [self._render(e.unit_id, e.level) for e in entries]
        manifest = Manifest(
            run_id=run_id,
            goal=goal,
            budget_tokens=budget_tokens,
            entries=entries,
            dropped=dropped,
            pinned_overflow=pinned_overflow,
        )
        self.store.save_manifest(manifest)
        return CompileResult(messages, manifest)

    # -- 内部 -------------------------------------------------------------

    def _pinned(self, u: ContextUnit) -> bool:
        return u.pinned or self.policy.is_pinned_type(u.type)

    def _want(self, u: ContextUnit) -> FoldLevel:
        if self._pinned(u):
            return FoldLevel.L0
        tokens = u.token_count
        if tokens <= 0:
            content = self.store.get_content(u.content_hash)
            tokens = 0 if content is None else count_tokens(content)
        if tokens <= self.policy.min_fold_tokens:
            return FoldLevel.L0
        return self.policy.fold_level(u.type)

    def _cost(self, u: ContextUnit, level: FoldLevel) -> int | None:
        """条目成本 = 内容 token + 消息标头 token（[type|来源|level|handle]）。"""
        if level is FoldLevel.L0:
            content = self.store.get_content(u.content_hash)
            if content is None:
                return None
            content_tokens = count_tokens(content)
        else:
            view = self.store.get_view(u.id, level)
            if view is None:
                try:
                    view = self.folder.fold(u.id, level)
                except Exception:
                    return None
            content_tokens = view.tokens
        return content_tokens + self._header_tokens(u, level)

    def _header_tokens(self, u: ContextUnit, level: FoldLevel) -> int:
        source = u.source_ref or u.authority.value
        header = (
            f"[{u.type.value} | 来源:{source} | {level.value} | "
            f"handle {handle_for(u.id)}]\n"
        )
        return count_tokens(header)

    def _reason(self, u: ContextUnit, level: FoldLevel) -> str:
        if self._pinned(u):
            if level is FoldLevel.L0:
                return "pinned constraint"
            return "pinned overflow -> handle"
        if level is self._want(u):
            if level is FoldLevel.L0:
                return "short content"
            return "policy fold"
        return "budget-ladder downgrade"

    def _render(self, unit_id: str, level: FoldLevel) -> str:
        unit = self.store.get_unit(unit_id)
        assert unit is not None
        if level is FoldLevel.L0:
            content = self.store.get_content(unit.content_hash) or ""
        else:
            content = self.store.get_view_content(unit_id, level) or ""
        source = unit.source_ref or unit.authority.value
        return (
            f"[{unit.type.value} | 来源:{source} | {level.value} | "
            f"handle {handle_for(unit.id)}]\n{content}"
        )

"""CtxWeft 门面：docs/design.md §8 定义的公开 API。

组件（Store / Folder / Compiler / TrustGate / Snapshotter）保持独立可用，
本门面把常用路径收敛为一次调用：record → compile → expand →
propose_memory → snapshot / restore。
"""

from __future__ import annotations

from ctxweft.compiler import CompileResult, Compiler
from ctxweft.folder import Folder, LLMChat
from ctxweft.policy import Policy
from ctxweft.snapshot import RestoreReport, Snapshotter
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.trust import MemoryDecision, TrustGate
from ctxweft.units import (
    Authority,
    ContextUnit,
    FoldLevel,
    Snapshot,
    UnitType,
    digest,
)


def _parse_store(spec: str) -> str:
    """接受 ``sqlite:///path`` / ``sqlite://:memory:`` / 裸路径。"""
    if spec.startswith("sqlite:///"):
        return spec[len("sqlite:///") :]
    if spec.startswith("sqlite://"):
        return spec[len("sqlite://") :] or ":memory:"
    return spec


class CtxWeft:
    """Context Lifecycle SDK 入口。

    v1 约定：
    - classify 由调用方显式指定 type（不做自动分类）；
    - 单元 id = ``{run_id}_{内容哈希前 12 位}``，同内容重复 record 幂等；
    - L1/L2/LQ 折叠需要注入 LLM（L0/L3 不需要）。
    """

    def __init__(
        self,
        policy: Policy | None = None,
        store: str | Store = ":memory:",
        run_id: str = "default",
        llm: LLMChat | None = None,
    ) -> None:
        self.policy = policy or Policy()
        self.store = store if isinstance(store, Store) else Store(_parse_store(store))
        self.run_id = run_id
        self.llm = llm
        self._folder = Folder(self.store, llm=llm, policy=self.policy)
        self._compiler = Compiler(self.store, self._folder, self.policy)
        self._gate = TrustGate(self.store, self.policy)
        self._snapshotter = Snapshotter(self.store)

    # -- 记录 -------------------------------------------------------------

    def record(
        self,
        type: UnitType | str,
        content: str,
        source: str | None = None,
        authority: Authority | str = Authority.USER,
        pinned: bool = False,
        priority: int = 0,
    ) -> ContextUnit:
        """记录一个 Typed Context Unit（原文只追加、不覆盖）。

        幂等：同内容重复 record 返回 store 中已存在的 unit——调用方拿到的
        元数据与实际参与编译的记录保持一致。
        """
        content_hash = digest(content)
        hex_part = content_hash.split(":", 1)[1]
        unit_id = f"{self.run_id}_{hex_part[:12]}"
        unit = ContextUnit(
            id=unit_id,
            run_id=self.run_id,
            type=type if isinstance(type, UnitType) else UnitType(type),
            content_ref=f"ctx://{unit_id}",
            source_ref=source,
            authority=authority if isinstance(authority, Authority) else Authority(authority),
            content_hash=content_hash,
            pinned=pinned,
            priority=priority,
            token_count=count_tokens(content),
        )
        stored, _ = self.store.record(unit, content)
        return stored

    # -- 编译 / 展开 ------------------------------------------------------

    def compile(self, goal: str, budget_tokens: int) -> CompileResult:
        """预算编译：返回 messages + manifest + tokens。"""
        return self._compiler.compile(self.run_id, goal=goal, budget_tokens=budget_tokens)

    def expand(
        self,
        handle: str,
        run_id: str | None = None,
        level: FoldLevel | str = FoldLevel.L0,
    ) -> str:
        """按 handle 展开内容（默认原文 L0）。"""
        lv = level if isinstance(level, FoldLevel) else FoldLevel(level)
        return self._folder.expand(handle, run_id or self.run_id, lv)

    # -- 记忆晋升 ---------------------------------------------------------

    def propose_memory(
        self,
        content: str,
        source: str,
        authority: Authority | str,
        unit_type: UnitType | str = UnitType.CONSTRAINT,
        supersedes: str | None = None,
    ) -> MemoryDecision:
        """记忆晋升（Trust Gate）：accepted / quarantined / rejected。"""
        auth = authority if isinstance(authority, Authority) else Authority(authority)
        ut = unit_type if isinstance(unit_type, UnitType) else UnitType(unit_type)
        return self._gate.propose_memory(
            self.run_id, content, source, auth, unit_type=ut, supersedes=supersedes
        )

    # -- 快照 -------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        return self._snapshotter.take(self.run_id)

    def restore(self, snapshot_id: str) -> RestoreReport:
        return self._snapshotter.restore(self.run_id, snapshot_id)

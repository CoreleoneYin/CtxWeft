"""多分辨率折叠与展开：L0 原文 → L1 摘要 → L2 要点 → LQ 引用 → L3 指针。

折叠 = 在不可变原文之上生成派生视图（原文永不改动，见 store.py）；
handle 贯穿所有层级：`h_<unit_id>`，expand 可按层级读回内容。
"""

from __future__ import annotations

import re
from typing import Protocol

from ctxweft.policy import Policy
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.units import DerivedView, Excerpt, FoldLevel


class LLMChat(Protocol):
    """folder 需要的 LLM 最小接口（可用真客户端或测试 stub）。"""

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict: ...


def handle_for(unit_id: str) -> str:
    """unit 的 handle。"""
    return f"h_{unit_id}"


def parse_handle(handle: str) -> str:
    """从 handle 解析 unit_id。"""
    if not handle.startswith("h_"):
        raise ValueError(f"invalid handle: {handle!r}")
    return handle[2:]


_SUMMARY_PROMPT = "请把以下内容压缩为不超过 {limit} 字的摘要：\n\n{content}"
_POINTS_PROMPT = (
    "请从以下内容中提取关键要点（每行一条，每条不超过 40 字，最多 6 条）；"
    "必须保留内容的来源页面编号与涉及的厂商代号：\n\n{content}"
)
_QUOTES_PROMPT = (
    "请从以下内容中逐字摘录 {n} 条最关键的事实性片段"
    "（预算、合规要求、报价、参数等），每条一行，必须与原文逐字一致、不得改写；"
    "优先摘录含厂商代号与报价参数的片段：\n\n{content}"
)


class Folder:
    """多分辨率折叠器：为 unit 生成派生视图并支持按 handle 展开。"""

    def __init__(
        self,
        store: Store,
        llm: LLMChat | None = None,
        policy: Policy | None = None,
    ) -> None:
        self.store = store
        self.llm = llm
        self.policy = policy or Policy()

    # -- fold -------------------------------------------------------------

    def fold(self, unit_id: str, level: FoldLevel) -> DerivedView:
        """为 unit 生成指定层级的派生视图并落库。"""
        unit = self.store.get_unit(unit_id)
        if unit is None:
            raise KeyError(f"unknown unit: {unit_id}")
        original = self.store.get_content(unit.content_hash)
        if original is None:
            raise RuntimeError(f"original content missing for {unit_id}")
        view_content = self._build_view_content(original, level)
        excerpts = (
            self._extract_excerpts(original, view_content)
            if level is FoldLevel.LQ
            else None
        )
        view = DerivedView(
            unit_id=unit_id,
            level=level,
            content_ref=f"ctx://view/{unit_id}/{level.value}",
            tokens=count_tokens(view_content),
            excerpts=excerpts,
        )
        self.store.save_view(view, view_content)
        return view

    def _build_view_content(self, original: str, level: FoldLevel) -> str:
        if level is FoldLevel.L0:
            return original
        if level is FoldLevel.L3:
            return "[handle 指针：可通过该 handle 展开原文与全部派生视图]"
        if self.llm is None:
            raise RuntimeError(f"fold 到 {level.value} 需要 LLM")
        if level is FoldLevel.L1:
            return self._llm(
                _SUMMARY_PROMPT.format(limit=self.policy.summary_max_chars, content=original)
            )
        if level is FoldLevel.L2:
            return self._llm(_POINTS_PROMPT.format(content=original))
        if level is FoldLevel.LQ:
            return self._llm(_QUOTES_PROMPT.format(n=4, content=original))
        raise ValueError(f"unsupported level: {level}")

    def _llm(self, prompt: str) -> str:
        assert self.llm is not None
        r = self.llm.chat([{"role": "user", "content": prompt}], max_tokens=2000)
        return r["text"].strip()

    @staticmethod
    def _extract_excerpts(original: str, quotes_text: str) -> list[Excerpt]:
        """把模型摘录逐字定位回原文（非逐字匹配的片段丢弃）。

        只剥离行首的列表标记（-、•、*、编号"1."等），不触碰内容本身——
        否则「50万元预算」这类以数字开头的引用会被误删成「万元预算」。
        """
        excerpts: list[Excerpt] = []
        for line in quotes_text.splitlines():
            line = line.strip()
            line = re.sub(r"^[-•*·]+\s*", "", line)
            line = re.sub(r"^\d+[.)、]\s*", "", line)
            if not line:
                continue
            idx = original.find(line)
            if idx >= 0:
                excerpts.append(Excerpt(offset=idx, length=len(line), text=line))
        return excerpts

    # -- expand -----------------------------------------------------------

    def expand(self, handle: str, run_id: str, level: FoldLevel = FoldLevel.L0) -> str:
        """按 handle + 层级读回内容；默认读原文（L0）。"""
        unit_id = parse_handle(handle)
        unit = self.store.get_unit(unit_id)
        if unit is None or unit.run_id != run_id:
            raise KeyError(f"unknown handle {handle!r} for run {run_id!r}")
        if level is FoldLevel.L0:
            content = self.store.get_content(unit.content_hash)
            if content is None:
                raise RuntimeError(f"original content missing for {unit_id}")
            return content
        view_content = self.store.get_view_content(unit_id, level)
        if view_content is None:
            raise KeyError(f"no {level.value} view for {unit_id}")
        return view_content

    def fold_unit_by_policy(self, unit_id: str) -> DerivedView:
        """按 Policy 的 fold 映射为 unit 生成默认层级视图。"""
        unit = self.store.get_unit(unit_id)
        if unit is None:
            raise KeyError(f"unknown unit: {unit_id}")
        return self.fold(unit_id, self.policy.fold_level(unit.type))

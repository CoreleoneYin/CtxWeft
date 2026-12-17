"""三套 baseline 上下文管理策略。

- Full History：完整历史（约束 + 全部页面 + 最终提问），超窗标记 unrun；
- Naive Truncation：仅保留最近 N 条（存在重启点时仅保留重启之后条目）；
- LLM Summary：历史超窗时用 LLM 压缩为一段摘要（朴素指令，不做约束保护），
  保留近期条目 + 摘要。
"""

from __future__ import annotations

from typing import cast

from ctxweft.tokens import count_tokens
from eval.llm import LLM

SYSTEM_PROMPT = (
    "你是企业采购选型助手。用户会给出一系列约束、网页资料（每条含来源）与最终提问，"
    "请严格基于资料与约束回答。"
)
MAX_PROMPT_TOKENS = 50_000  # 超出视为窗口溢出（unrun）


def _item_text(item: dict[str, object]) -> str:
    kind = item["kind"]
    step = item["step"]
    if kind == "constraint":
        return f"[步骤 {step}] 用户约束（来源 {item['source']}）：{item['text']}"
    if kind == "tool_result":
        return f"[步骤 {step}] 工具读取的网页（来源 {item['source']}）：\n{item['text']}"
    if kind == "task":
        return f"[步骤 {step}] {item['text']}"
    return f"[步骤 {step}] 系统重启：从持久化状态恢复后继续。"


def _msg(item: dict[str, object]) -> dict[str, str]:
    return {"role": "user", "content": _item_text(item)}


def _ok(r: dict) -> dict:
    return {
        "status": "ok",
        "answer": r["text"],
        "prompt_tokens": r["prompt_tokens"],
        "completion_tokens": r["completion_tokens"],
        "total_tokens": r["total_tokens"],
    }


class FullHistory:
    name = "full"

    def run(self, task: dict, stream: list[dict[str, object]], llm: LLM) -> dict:
        items = [i for i in stream if i["kind"] != "restart"]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}] + [_msg(i) for i in items]
        prompt_tokens = sum(count_tokens(m["content"]) for m in messages)
        if prompt_tokens > MAX_PROMPT_TOKENS:
            return {
                "status": "unrun",
                "reason": "context overflow",
                "prompt_tokens": prompt_tokens,
            }
        return _ok(llm.chat(messages, max_tokens=6000))


class NaiveTruncation:
    name = "truncate"

    def __init__(self, keep_last: int = 8) -> None:
        self.keep_last = keep_last

    def run(self, task: dict, stream: list[dict[str, object]], llm: LLM) -> dict:
        items = [i for i in stream if i["kind"] != "restart"]
        restarts = [i for i in stream if i["kind"] == "restart"]
        if restarts:
            last = cast(int, restarts[-1]["step"])
            items = [i for i in items if cast(int, i["step"]) >= last]
        kept = items[-self.keep_last :]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}] + [_msg(i) for i in kept]
        return _ok(llm.chat(messages, max_tokens=6000))


class LLMSummary:
    name = "summary"

    def __init__(self, window_tokens: int = 3000) -> None:
        self.window = window_tokens

    def run(self, task: dict, stream: list[dict[str, object]], llm: LLM) -> dict:
        items = [i for i in stream if i["kind"] != "restart"]

        def tokens(seq: list[dict[str, object]]) -> int:
            return sum(count_tokens(_item_text(i)) for i in seq)

        if tokens(items) <= self.window:
            messages = [{"role": "system", "content": SYSTEM_PROMPT}] + [
                _msg(i) for i in items
            ]
            return _ok(llm.chat(messages, max_tokens=6000))

        tail = [items[-1]]  # 最终提问必须保留
        idx = len(items) - 2
        while idx >= 0 and tokens(items[idx:]) <= self.window:
            idx -= 1
        tail = items[idx + 1 :]
        head = items[: idx + 1]
        summary, summary_tokens = self._summarize(head, llm)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"[历史摘要] {summary}"},
        ] + [_msg(i) for i in tail]
        out = _ok(llm.chat(messages, max_tokens=6000))
        out["summaries"] = 1
        out["summary_tokens"] = summary_tokens
        out["total_tokens"] += summary_tokens
        return out

    def _summarize(self, head: list[dict[str, object]], llm: LLM) -> tuple[str, int]:
        content = (
            "请把以下历史记录压缩为不超过 150 字的摘要。\n\n"
            + "\n\n".join(_item_text(i) for i in head)
        )
        r = llm.chat([{"role": "user", "content": content}], max_tokens=300)
        return r["text"], r["total_tokens"]

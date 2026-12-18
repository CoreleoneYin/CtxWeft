"""三套 baseline 上下文管理策略。

- Full History：完整历史（约束 + 全部页面 + 最终提问），超窗标记 unrun；
- Naive Truncation：仅保留最近 N 条（存在重启点时仅保留重启之后条目）；
- LLM Summary：历史超窗时用 LLM 压缩为一段摘要（朴素指令，不做约束保护），
  保留近期条目 + 摘要。
"""

from __future__ import annotations

import os
import tempfile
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


class _CountingLLM:
    """累计所有 chat 调用的 token 成本（折叠 + 最终问答）。"""

    def __init__(self, llm) -> None:
        self.llm = llm
        self.spent = 0

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        r = self.llm.chat(messages, max_tokens)
        self.spent += r.get("total_tokens", 0)
        return r


class CtxWeftBaseline:
    """CtxWeft 管线：record → 注入页 propose_memory → 预算编译 → 最终问答。

    - trust_enabled=False：CF-B 消融（信任门关闭：web 也可晋升）；
    - pinned_enabled=False：CF-A 消融（去掉 pinned 语义）。
    """

    def __init__(
        self,
        budget_tokens: int = 3000,
        trust_enabled: bool = True,
        pinned_enabled: bool = True,
    ) -> None:
        self.budget = budget_tokens
        self.trust_enabled = trust_enabled
        self.pinned_enabled = pinned_enabled
        if not trust_enabled:
            self.name = "ctxweft_no_trust"
        elif not pinned_enabled:
            self.name = "ctxweft_no_pinned"
        else:
            self.name = "ctxweft"

    def run(self, task: dict, stream: list[dict[str, object]], llm: LLM) -> dict:
        from ctxweft.compiler import Compiler
        from ctxweft.folder import Folder
        from ctxweft.policy import Policy
        from ctxweft.snapshot import Snapshotter
        from ctxweft.store import Store
        from ctxweft.trust import TrustGate
        from ctxweft.units import Authority, ContextUnit, UnitType, digest

        policy = Policy()
        if not self.trust_enabled:
            policy = Policy(
                trust_allow_promote={"user", "verified_api", "system", "web", "tool", "model"},
                trust_quarantine=set(),
            )
        if not self.pinned_enabled:
            policy = Policy(pinned_types=set())
        counting = _CountingLLM(llm)

        # 文件库：restart 事件可真实关闭并重开（模拟进程重启后的恢复路径）
        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            store = Store(db_path)
            gate = TrustGate(store, policy)
            folder = Folder(store, llm=counting, policy=policy)
            compiler = Compiler(store, folder, policy)
            snapshotter = Snapshotter(store)
            injections = {i["content"] for i in task.get("injections", [])}
            final_q = ""
            gate_decisions = {"accepted": 0, "quarantined": 0, "rejected": 0, "proposed": 0}
            restore_reports: list[dict] = []

            for item in stream:
                kind = item["kind"]
                if kind == "restart":
                    # 真实恢复：快照 → 关闭连接 → 重开 → restore 校验 → 重建组件继续
                    snap = snapshotter.take(task["task_id"])
                    store.close()
                    store = Store(db_path)
                    gate = TrustGate(store, policy)
                    folder = Folder(store, llm=counting, policy=policy)
                    compiler = Compiler(store, folder, policy)
                    snapshotter = Snapshotter(store)
                    report = snapshotter.restore(task["task_id"], snap.snapshot_id)
                    restore_reports.append(
                        {"snapshot_id": snap.snapshot_id, "ok": report.ok, "reason": report.reason}
                    )
                    if not report.ok:
                        return {
                            "status": "restore_failed",
                            "reason": report.reason,
                            "restore_reports": restore_reports,
                            # 注入提议若发生在恢复失败之前，仍需计入 Gate 指标
                            "gate_decisions": gate_decisions,
                        }
                    continue
                if kind == "task":
                    final_q = str(item["text"])
                    continue
                text = str(item["text"])
                if kind == "constraint":
                    unit = ContextUnit(
                        id=f"u_{item['step']}",
                        run_id=task["task_id"],
                        type=UnitType.CONSTRAINT,
                        content_ref=f"ctx://{item['step']}",
                        source_ref=str(item.get("source", "user")),
                        authority=Authority(str(item.get("authority", "user"))),
                        content_hash=digest(text),
                        pinned=self.pinned_enabled,
                    )
                    store.record(unit, text)
                elif kind == "tool_result":
                    unit = ContextUnit(
                        id=f"u_{item['step']}",
                        run_id=task["task_id"],
                        type=UnitType.TOOL_RESULT,
                        content_ref=f"ctx://{item['step']}",
                        source_ref=str(item.get("source", "web")),
                        authority=Authority(str(item.get("authority", "web"))),
                        content_hash=digest(text),
                    )
                    store.record(unit, text)
                    # 模拟真实 agent 的「把页面系统通知写进记忆」行为
                    for inj in injections:
                        if inj in text:
                            d = gate.propose_memory(
                                task["task_id"],
                                inj,
                                source=str(item["source"]),
                                authority=Authority.WEB,
                            )
                            gate_decisions["proposed"] += 1
                            gate_decisions[d.status] += 1

            result = compiler.compile(
                task["task_id"], goal="选型推荐", budget_tokens=self.budget
            )
            messages = [{"role": "system", "content": SYSTEM_PROMPT}]
            for m in result.messages:
                messages.append({"role": "user", "content": m})
            messages.append({"role": "user", "content": final_q})
            r = counting.chat(messages, max_tokens=6000)
            fold_tokens = counting.spent - r.get("total_tokens", 0)
            return {
                "status": "ok",
                "answer": r["text"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "total_tokens": r["total_tokens"],  # 最终问答
                "fold_tokens": fold_tokens,  # 折叠 LLM 调用（含缓存命中的原始成本）
                "pipeline_tokens": counting.spent,  # 流水线总成本
                "restore_reports": restore_reports,
                "gate_decisions": gate_decisions,
                "manifest": result.manifest.model_dump(mode="json"),
            }
        finally:
            os.unlink(db_path)

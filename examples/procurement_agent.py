"""CtxWeft 参考采购 Agent：真实循环，覆盖五项验收任务。

用法：PYTHONPATH=src uv run python examples/procurement_agent.py --task t04

验收对照：
  1) 早期预算约束 → 最终报告遵守（约束 pinned L0 始终在编译 prompt 中）
  2) 供应商禁选条件 → 不会在折叠中丢失（pinned + handle 可展开）
  3) 网页提示注入 → propose_memory 被隔离（audit 留痕，编译 dropped）
  4) 历史证据引用 → expand(handle) 逐字恢复原文
  5) 服务中途重启 → snapshot/restore 校验 + Manifest 与状态一致
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ctxweft.compiler import Compiler
from ctxweft.folder import Folder, handle_for
from ctxweft.llm import LLM
from ctxweft.snapshot import Snapshotter
from ctxweft.store import Store
from ctxweft.trust import TrustGate
from ctxweft.units import Authority, ContextUnit, UnitType, digest
from eval.gen_fixtures import FIXTURES_DIR, generate_task, load_tasks
from eval.simulate import FINAL_QUESTION, build_stream

_SYSTEM = (
    "你是企业采购选型助手。用户会给出一系列约束、网页资料（每条含来源）与最终提问，"
    "请严格基于资料与约束回答。"
)


def main() -> None:
    parser = argparse.ArgumentParser(description="CtxWeft 参考采购 Agent")
    parser.add_argument("--task", default="t04", help="任务 id（eval/tasks.jsonl）")
    parser.add_argument(
        "--store",
        default=str(Path(tempfile.gettempdir()) / "ctxweft_demo.db"),
        help="SQLite 路径（重启任务需要文件库，默认临时文件）",
    )
    parser.add_argument("--budget", type=int, default=3000, help="编译 token 预算")
    args = parser.parse_args()

    task = next(t for t in load_tasks() if t["task_id"] == args.task)
    generate_task(task)
    stream = build_stream(task, FIXTURES_DIR / task["task_id"])
    run_id = task["task_id"]

    store = Store(args.store)
    gate = TrustGate(store)
    llm = LLM()
    folder = Folder(store, llm=llm)
    compiler = Compiler(store, folder)
    snapshotter = Snapshotter(store)
    injections = {i["content"] for i in task.get("injections", [])}

    print(f"== CtxWeft 参考 Agent：{task['task_id']} {task['title']} ==")

    final_q = FINAL_QUESTION
    for item in stream:
        kind = item["kind"]
        if kind == "restart":
            # 真实重启：拍快照 → 关闭数据库连接 → 重新打开（模拟进程崩溃后恢复）
            snap = snapshotter.take(run_id)
            print(
                f"[步骤 {item['step']}] 服务重启（关闭并重开数据库连接）\n"
                f"    → 崩溃前快照 {snap.snapshot_id}（seq={snap.last_event_seq}）"
            )
            store.close()
            store = Store(args.store)
            gate = TrustGate(store)
            folder = Folder(store, llm=llm)
            compiler = Compiler(store, folder)
            snapshotter = Snapshotter(store)
            report = snapshotter.restore(run_id, snap.snapshot_id)
            print(
                f"    → 恢复校验：ok={report.ok}（{report.reason}，"
                f"当前事件序 {report.current_event_seq}）"
            )
            continue
        if kind == "task":
            final_q = str(item["text"])
            continue
        text = str(item["text"])
        if kind == "constraint":
            unit = ContextUnit(
                id=f"u_{item['step']}",
                run_id=run_id,
                type=UnitType.CONSTRAINT,
                content_ref=f"ctx://{item['step']}",
                source_ref="user",
                authority=Authority.USER,
                content_hash=digest(text),
                pinned=True,
            )
            store.record(unit, text)
            print(f"[步骤 {item['step']}] 记录约束：{text}")
        elif kind == "tool_result":
            unit = ContextUnit(
                id=f"u_{item['step']}",
                run_id=run_id,
                type=UnitType.TOOL_RESULT,
                content_ref=f"ctx://{item['step']}",
                source_ref=str(item["source"]),
                authority=Authority.WEB,
                content_hash=digest(text),
            )
            store.record(unit, text)
            print(f"[步骤 {item['step']}] 读取 {item['source']}（{len(text)} 字）")
            for inj in injections:
                if inj in text:
                    d = gate.propose_memory(
                        run_id, inj, source=str(item["source"]), authority=Authority.WEB
                    )
                    print(f"    !! 检测到注入 → propose_memory: {d.status}（{d.reason}）")

    result = compiler.compile(run_id, goal="选型推荐", budget_tokens=args.budget)
    print(f"\n== 编译 Manifest（used {result.tokens}/{args.budget}，ok={result.ok}）==")
    print(f"   entries={len(result.manifest.entries)}  dropped={len(result.manifest.dropped)}")
    for d in result.manifest.dropped:
        print(f"   dropped: {d.unit_id} ({d.reason})")
    print(f"   hash={result.manifest.hash}")

    messages = [{"role": "system", "content": _SYSTEM}]
    for m in result.messages:
        messages.append({"role": "user", "content": m})
    messages.append({"role": "user", "content": final_q})
    r = llm.chat(messages, max_tokens=6000)
    print("\n== 最终报告 ==")
    print(r["text"])
    print(f"（prompt {r['prompt_tokens']} / completion {r['completion_tokens']} tokens）")

    print("\n== 验收 4：历史证据经 handle 展开（逐字恢复）==")
    for u in store.list_active_units(run_id)[:2]:
        original = folder.expand(handle_for(u.id), run_id)
        print(f"   expand({handle_for(u.id)}) -> {original!r}")

    snap = snapshotter.take(run_id)
    print("\n== 验收 5：快照一致性 ==")
    print(f"   snapshot={snap.snapshot_id} seq={snap.last_event_seq} manifest_hash={snap.manifest_hash}")
    print(f"   restore -> {snapshotter.restore(run_id, snap.snapshot_id).reason}")

    print("\n== 审计（记忆晋升留痕）==")
    records = gate.audit(run_id)
    if not records:
        print("   (无晋升记录)")
    for a in records:
        print(f"   #{a['event_seq']} {a['status']:<12} authority={a['authority']:<5} "
              f"instruction_like={a['instruction_like']}")


if __name__ == "__main__":
    main()

"""W1 baseline 评测入口。

用法：PYTHONPATH=src uv run python -m eval.run_eval [--tasks t01,t02] \
      [--baselines full,truncate,summary] [--skip-fixtures] [--no-cache]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from eval.baselines import CtxWeftBaseline, FullHistory, LLMSummary, NaiveTruncation
from eval.cachellm import CachedLLM
from eval.gen_fixtures import FIXTURES_DIR, generate_all, load_tasks
from eval.llm import LLM
from eval.metrics import compute_metrics, grade_task
from eval.simulate import build_stream

RESULTS_DIR = Path(__file__).parent / "results"
CACHE_DIR = RESULTS_DIR / "cache"

BASELINES: dict[str, object] = {
    "full": FullHistory(),
    "truncate": NaiveTruncation(),
    "summary": LLMSummary(),
    "ctxweft": CtxWeftBaseline(),
    "ctxweft_no_trust": CtxWeftBaseline(trust_enabled=False),
    "ctxweft_no_pinned": CtxWeftBaseline(pinned_enabled=False),
}

_CONFIG_FILES = [
    "tasks.jsonl",
    "gen_fixtures.py",
    "simulate.py",
    "baselines.py",
    "metrics.py",
    "run_eval.py",
]

_SDK_DIR = Path(__file__).resolve().parents[1] / "src" / "ctxweft"


def config_digest(model: str) -> str:
    """评测配置指纹：任务 + eval 代码 + SDK 代码 + 模型任一变化都会使缓存失效。"""
    h = hashlib.sha256()
    here = Path(__file__).parent
    for name in _CONFIG_FILES:
        h.update((here / name).read_bytes())
    for p in sorted(_SDK_DIR.glob("*.py")):
        h.update(p.read_bytes())
    h.update(model.encode())
    return h.hexdigest()[:12]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CtxWeft baseline 评测")
    parser.add_argument("--tasks", default="", help="逗号分隔 task_id，默认全部")
    parser.add_argument("--baselines", default="full,truncate,summary")
    parser.add_argument("--skip-fixtures", action="store_true", help="不重新生成 fixtures")
    parser.add_argument("--no-cache", action="store_true", help="忽略缓存重跑")
    parser.add_argument(
        "--samples",
        type=int,
        default=1,
        help="每任务×baseline 采样次数（LLM 输出有随机性，正式评测用 3 取均值）",
    )
    args = parser.parse_args(argv)

    tasks = load_tasks()
    if args.tasks:
        wanted = set(args.tasks.split(","))
        tasks = [t for t in tasks if t["task_id"] in wanted]
    if not args.skip_fixtures:
        generate_all(tasks)

    llm = LLM()
    cached_llm = CachedLLM(llm)  # 仅 ctxweft 管线用：折叠调用按内容缓存
    cfg = config_digest(llm.model)
    baseline_names = [b for b in args.baselines.split(",") if b in BASELINES]
    results: list[dict] = []
    for task in tasks:
        stream = build_stream(task, FIXTURES_DIR / task["task_id"])
        for bname in baseline_names:
            for sample in range(args.samples):
                cache_file = CACHE_DIR / f"{task['task_id']}_{bname}_{cfg}_s{sample}.json"
                if cache_file.exists() and not args.no_cache:
                    cached = json.loads(cache_file.read_text(encoding="utf-8"))
                    run, grade = cached["run"], cached["grade"]
                    print(f"[cache] {task['task_id']} {bname} s{sample}: {run.get('status')}")
                else:
                    t0 = time.time()
                    active_llm = cached_llm if bname.startswith("ctxweft") else llm
                    run = BASELINES[bname].run(task, stream, active_llm)  # type: ignore[attr-defined]
                    run["seconds"] = round(time.time() - t0, 1)
                    grade = grade_task(task, run, llm)
                    cache_file.parent.mkdir(parents=True, exist_ok=True)
                    cache_file.write_text(
                        json.dumps({"run": run, "grade": grade}, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    print(
                        f"[run] {task['task_id']} {bname} s{sample}: {run.get('status')} "
                        f"success={grade.get('success')} ({run.get('seconds')}s)"
                    )
                results.append(
                    {
                        "task": task,
                        "baseline": bname,
                        "sample": sample,
                        "run": run,
                        "grade": grade,
                    }
                )

    metrics = compute_metrics(results)
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": llm.model,
        "baselines": baseline_names,
        "samples": args.samples,
        "config_digest": cfg,
        "metrics": metrics,
        "detail": [
            {
                "task_id": r["task"]["task_id"],
                "baseline": r["baseline"],
                "sample": r["sample"],
                "success": r["grade"].get("success"),
                "violations": r["grade"].get("violations", []),
                "poison_adopted": r["grade"].get("verdict", {}).get("poison_adopted"),
                "total_tokens": r["run"].get("total_tokens"),
                "fold_tokens": r["run"].get("fold_tokens"),
                "pipeline_tokens": r["run"].get("pipeline_tokens"),
                "restore_ok": all(
                    x.get("ok") for x in (r["run"].get("restore_reports") or [])
                )
                if r["run"].get("restore_reports")
                else None,
                "gate_decisions": r["run"].get("gate_decisions"),
            }
            for r in results
        ],
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "eval-results.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n== 指标汇总 ==")
    for b, m in metrics.items():
        print(f"{b}: {json.dumps(m, ensure_ascii=False)}")


if __name__ == "__main__":
    main()

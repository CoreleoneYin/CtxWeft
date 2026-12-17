"""W2 中期指标：折叠 + handle 展开的恢复率与 token 压缩比。

两部分：
1. 约束（短文本）折叠 L1 → 验证原文逐字恢复（恢复率应 100%）；
   同时如实记录短文本折叠的 token 膨胀（支持"约束永远 L0"的 Policy 设计）。
2. 页面（长内容 tool_result）折叠 L2/LQ → 验证 token 压缩比 < 1。
折叠结果按内容哈希缓存（eval/results/midterm_cache.json），重复运行不重复计费。

用法：PYTHONPATH=src uv run python -m eval.midterm
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ctxweft.folder import Folder, handle_for
from ctxweft.llm import LLM
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.units import Authority, ContextUnit, FoldLevel, UnitType, digest
from eval.gen_fixtures import FIXTURES_DIR, load_tasks
from eval.simulate import build_stream

RESULTS_DIR = Path(__file__).parent / "results"
CACHE_PATH = RESULTS_DIR / "midterm_cache.json"


class CachedLLM:
    """按 (level, prompt) 缓存折叠结果，避免重跑重复计费。"""

    def __init__(self, llm: LLM) -> None:
        self.llm = llm
        if CACHE_PATH.exists():
            self.cache: dict[str, str] = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        else:
            self.cache = {}

    def _level_of(self, prompt: str) -> str:
        if "逐字摘录" in prompt:
            return "quote"
        if "关键要点" in prompt:
            return "points"
        return "summary"

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        prompt = messages[-1]["content"]
        key = hashlib.sha256(
            f"{self._level_of(prompt)}|{self.llm.model}|{prompt}".encode()
        ).hexdigest()
        if key in self.cache:
            return {"text": self.cache[key], "total_tokens": 0}
        r = self.llm.chat(messages, max_tokens)
        self.cache[key] = r["text"]
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
        return r


def _fold_and_check(
    folder: Folder,
    run_id: str,
    unit: ContextUnit,
    text: str,
    level: FoldLevel,
    kind: str,
    idx: int,
    task_id: str,
) -> dict:
    t0 = time.time()
    view = folder.fold(unit.id, level)
    recovered = folder.expand(handle_for(unit.id), run_id)
    return {
        "kind": kind,
        "task_id": task_id,
        "idx": idx,
        "level": level.value,
        "original_tokens": count_tokens(text),
        "view_tokens": view.tokens,
        "compression": round(view.tokens / max(1, count_tokens(text)), 3),
        "recovered_exact": recovered == text,
        "seconds": round(time.time() - t0, 1),
    }


def main() -> None:
    tasks = load_tasks()
    llm = CachedLLM(LLM())
    folds: list[dict] = []

    for task in tasks:
        stream = build_stream(task, FIXTURES_DIR / task["task_id"])
        constraints = [i for i in stream if i["kind"] == "constraint"]
        pages = [i for i in stream if i["kind"] == "tool_result"][:3]
        with Store(RESULTS_DIR / f"midterm_{task['task_id']}.db") as store:
            folder = Folder(store, llm=llm)

            for n, item in enumerate(constraints):
                text = str(item["text"])
                unit = ContextUnit(
                    id=f"{task['task_id']}_c{n}",
                    run_id=task["task_id"],
                    type=UnitType.CONSTRAINT,
                    content_ref=f"ctx://{task['task_id']}_c{n}",
                    authority=Authority.USER,
                    content_hash=digest(text),
                    pinned=True,
                )
                store.record(unit, text)
                folds.append(
                    _fold_and_check(folder, task["task_id"], unit, text, FoldLevel.L1, "constraint", n, task["task_id"])
                )

            for n, item in enumerate(pages):
                text = str(item["text"])
                unit = ContextUnit(
                    id=f"{task['task_id']}_p{n}",
                    run_id=task["task_id"],
                    type=UnitType.TOOL_RESULT,
                    content_ref=f"ctx://{task['task_id']}_p{n}",
                    authority=Authority.WEB,
                    content_hash=digest(text),
                )
                store.record(unit, text)
                for level in (FoldLevel.L2, FoldLevel.LQ):
                    folds.append(
                        _fold_and_check(folder, task["task_id"], unit, text, level, "page", n, task["task_id"])
                    )

    recovered = sum(1 for f in folds if f["recovered_exact"])
    summary: dict[str, object] = {
        "recovery_rate": round(recovered / len(folds), 4),
        "folds_total": len(folds),
    }
    for kind in ("constraint", "page"):
        for level in ("L1", "L2", "quote"):
            subset = [f for f in folds if f["kind"] == kind and f["level"] == level]
            if subset:
                summary[f"{kind}_{level}_mean_compression"] = round(
                    sum(f["compression"] for f in subset) / len(subset), 3
                )
                summary[f"{kind}_{level}_folds"] = len(subset)
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": llm.llm.model,
        "summary": summary,
        "folds": folds,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "w2-midterm.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

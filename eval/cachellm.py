"""折叠调用缓存：按 (level, model, prompt) 缓存 LLM 折叠结果。

只缓存折叠类 prompt（摘要/要点/摘录标记），最终问答等普通调用不缓存，
保证 --samples 采样不被缓存冻结。缓存文件与 eval/midterm.py 共用。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

CACHE_PATH = Path(__file__).parent / "results" / "midterm_cache.json"

_CACHE_MARKERS = ("压缩为不超过", "关键要点", "逐字摘录")


def _level_of(prompt: str) -> str:
    if "逐字摘录" in prompt:
        return "quote"
    if "关键要点" in prompt:
        return "points"
    return "summary"


class CachedLLM:
    """包装真实 LLM 客户端，折叠类调用按内容哈希缓存。"""

    def __init__(self, llm) -> None:
        self.llm = llm
        if CACHE_PATH.exists():
            self.cache: dict[str, str] = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        else:
            self.cache = {}

    def _save(self) -> None:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        prompt = messages[-1]["content"]
        cacheable = any(m in prompt for m in _CACHE_MARKERS)
        key = hashlib.sha256(
            f"{_level_of(prompt)}|{self.llm.model}|{prompt}".encode()
        ).hexdigest()
        if cacheable and key in self.cache:
            return {"text": self.cache[key], "total_tokens": 0}
        r = self.llm.chat(messages, max_tokens)
        if cacheable:
            self.cache[key] = r["text"]
            self._save()
        return r

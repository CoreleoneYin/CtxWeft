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
    """包装真实 LLM 客户端，折叠类调用按内容哈希缓存。

    缓存条目保存真实调用时的 token 成本：命中时返回原始成本
    （供流水线总成本统计），而不是 0。
    """

    def __init__(self, llm) -> None:
        self.llm = llm
        raw: dict[str, object] = {}
        if CACHE_PATH.exists():
            raw = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        self.cache: dict[str, dict] = {}
        for k, v in raw.items():
            # 旧格式（值为纯文本、无成本信息）视为无效——不复用，避免低估成本
            if isinstance(v, dict) and "tokens" in v:
                self.cache[k] = {"text": v["text"], "tokens": v["tokens"]}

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
            entry = self.cache[key]
            return {
                "text": entry["text"],
                "total_tokens": entry.get("tokens", 0),
                "cached": True,
            }
        r = self.llm.chat(messages, max_tokens)
        if cacheable:
            self.cache[key] = {"text": r["text"], "tokens": r.get("total_tokens", 0)}
            self._save()
        return r

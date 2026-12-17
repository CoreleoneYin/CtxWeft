"""Token 计数：tiktoken 精确计数 + 近似估算回退。

DeepSeek 等 OpenAI 兼容模型不暴露官方 tokenizer 时，统一用 cl100k_base 近似；
评测中所有方法共用同一计数口径，相对比较一致。
"""

from __future__ import annotations

import logging

try:
    import tiktoken
except ImportError:  # pragma: no cover
    tiktoken = None

logger = logging.getLogger(__name__)

_DEFAULT_ENCODING = "cl100k_base"


def _encoding_for(model: str | None):
    """取 tiktoken 编码器；不可用则返回 None。"""
    if tiktoken is None:
        return None
    if model:
        try:
            return tiktoken.encoding_for_model(model)
        except KeyError:
            logger.debug(
                "no tiktoken encoding for %r, fallback to %s", model, _DEFAULT_ENCODING
            )
    try:
        return tiktoken.get_encoding(_DEFAULT_ENCODING)
    except Exception:  # pragma: no cover - 编码表下载失败等
        return None


def _approx(text: str) -> int:
    """无 tiktoken 时的粗略估算：英文约 4 字符/token，CJK 约 1.5 字符/token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(cjk / 1.5 + other / 4))


def count_tokens(text: str, model: str | None = None) -> int:
    """估算文本 token 数。优先 tiktoken，失败则近似估算。"""
    if not text:
        return 0
    enc = _encoding_for(model)
    if enc is not None:
        return len(enc.encode(text))
    return _approx(text)

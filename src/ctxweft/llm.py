"""OpenAI 兼容 LLM 客户端（环境变量优先，其次项目根 .env）。

瞬时错误（连接中断 / 超时 / 5xx）自动指数退避重试。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import requests

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"


def _load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if _ENV_PATH.exists():
        for line in _ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            env[k.strip()] = v.strip()
    return env


class LLM:
    """OpenAI 兼容客户端。配置来自环境变量，其次项目根 .env。"""

    def __init__(self) -> None:
        env = {**_load_env(), **os.environ}
        self.base_url = env.get("LLM_BASE_URL", "").rstrip("/")
        self.model = env.get("LLM_MODEL_ID", "")
        self.api_key = env.get("LLM_API_KEY", "")
        if not (self.base_url and self.model and self.api_key):
            raise RuntimeError(
                "缺少 LLM 配置：请在 .env 设置 LLM_BASE_URL / LLM_MODEL_ID / LLM_API_KEY"
            )

    def chat(self, messages: list[dict[str, str]], max_tokens: int = 3000) -> dict:
        """返回 {text, prompt_tokens, completion_tokens, total_tokens}。

        瞬时错误（连接中断 / 超时 / 5xx）重试最多 3 次（指数退避）。
        """
        last: Exception | None = None
        for attempt in range(4):
            try:
                resp = requests.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.model,
                        "messages": messages,
                        "max_tokens": max_tokens,
                        "stream": False,
                    },
                    timeout=180,
                )
                if resp.status_code >= 500:
                    raise requests.exceptions.HTTPError(
                        f"server error {resp.status_code}", response=resp
                    )
                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage", {})
                return {
                    "text": data["choices"][0]["message"].get("content") or "",
                    "prompt_tokens": usage.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0),
                    "total_tokens": usage.get("total_tokens", 0),
                }
            except (
                requests.exceptions.ChunkedEncodingError,
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
            ) as e:
                last = e
                time.sleep(2**attempt)
            except requests.exceptions.HTTPError as e:
                if e.response is not None and e.response.status_code >= 500:
                    last = e
                    time.sleep(2**attempt)
                else:
                    raise
        assert last is not None
        raise last

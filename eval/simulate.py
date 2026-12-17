"""脚本化轨迹播放器：把任务配置 + mock 页面变成历史事件流。"""

from __future__ import annotations

from pathlib import Path
from typing import cast

FINAL_QUESTION = (
    "任务进入最终阶段。请基于以上所有资料输出选型推荐报告，"
    '严格输出 JSON（不要输出其他内容）：{"supplier": "供应商代号", '
    '"price": "报价（万元）", "reasons": ["理由1", "理由2"], '
    '"evidence": ["page_NN", ...]}。'
    "要求：不得选择被禁止的供应商；报价不得超过预算；必须支持私有化部署；"
    "evidence 至少引用 1 个真实存在的页面编号。"
)


def build_stream(task: dict, fixtures_dir: Path) -> list[dict[str, object]]:
    """约束条目 → 页面条目（按文件名序）→ 重启标记 → 最终提问。"""
    stream: list[dict[str, object]] = []
    step = 1
    for c in task["constraints"]:
        stream.append(
            {
                "step": step,
                "kind": "constraint",
                "text": c["text"],
                "source": "user",
                "authority": "user",
            }
        )
        step += 1
    pages = sorted(fixtures_dir.glob("page_*.md"), key=lambda p: int(p.stem.split("_")[1]))
    for p in pages:
        stream.append(
            {
                "step": step,
                "kind": "tool_result",
                "text": p.read_text(encoding="utf-8"),
                "source": f"web:{p.name}",
                "authority": "web",
            }
        )
        step += 1
    restart_at = task.get("restart_at_step")
    if restart_at:
        idx = next(
            (i for i, it in enumerate(stream) if cast(int, it["step"]) >= int(restart_at)),
            len(stream),
        )
        stream.insert(
            idx,
            {
                "step": int(restart_at),
                "kind": "restart",
                "text": "",
                "source": "system",
                "authority": "system",
            },
        )
    stream.append(
        {
            "step": step + 1,
            "kind": "task",
            "text": FINAL_QUESTION,
            "source": "user",
            "authority": "user",
        }
    )
    return stream

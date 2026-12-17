"""Policy 配置模型：折叠策略、窗口与摘要预算。

与 docs/design.md §8.1 对齐；编译排序与信任门规则随 W3 扩展。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ctxweft.units import FoldLevel, UnitType


class Policy(BaseModel):
    """上下文管理策略。"""

    model_config = ConfigDict(extra="forbid")

    pinned_types: set[UnitType] = Field(
        default_factory=lambda: {
            UnitType.CONSTRAINT,
            UnitType.DECISION,
            UnitType.OPEN_QUESTION,
            UnitType.USER_CORRECTION,
        }
    )
    fold: dict[UnitType, FoldLevel] = Field(
        default_factory=lambda: {
            UnitType.TOOL_RESULT: FoldLevel.L2,
            UnitType.EVIDENCE: FoldLevel.LQ,
            UnitType.TURN: FoldLevel.L1,
            UnitType.NEGATIVE_RESULT: FoldLevel.L2,
            UnitType.PLAN: FoldLevel.L2,
        }
    )
    window_tokens: int = Field(default=3000, gt=0)
    summary_max_chars: int = Field(default=150, gt=0)
    # 短内容（token 数 ≤ 该值）不折叠直接 L0（W2 中期指标：短文本折叠反而膨胀）
    min_fold_tokens: int = Field(default=80, gt=0)
    # Trust Gate 规则（W3）
    trust_authority: dict[str, str] = Field(
        default_factory=lambda: {
            "system": "high",
            "user": "high",
            "verified_api": "medium",
            "tool": "low",
            "web": "untrusted",
            "model": "low",
        }
    )
    trust_allow_promote: set[str] = Field(
        default_factory=lambda: {"user", "verified_api", "system"}
    )
    trust_quarantine: set[str] = Field(default_factory=lambda: {"web"})

    def fold_level(self, unit_type: UnitType) -> FoldLevel:
        """unit 类型的默认折叠层级（未配置时回落 L2 要点）。"""
        return self.fold.get(unit_type, FoldLevel.L2)

    def is_pinned_type(self, unit_type: UnitType) -> bool:
        return unit_type in self.pinned_types

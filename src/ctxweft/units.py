"""Typed Context Unit 与 Source 数据模型（pydantic v2）。

数据模型定义见 docs/design.md §6。本模块只定义结构与校验，不含持久化逻辑
（持久化在 store.py，W2）。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


# ---------------------------------------------------------------------------
# 枚举
# ---------------------------------------------------------------------------


class UnitType(str, Enum):
    """ContextUnit 的类型（docs/design.md §6.1）。"""

    CONSTRAINT = "constraint"
    DECISION = "decision"
    OPEN_QUESTION = "open_question"
    EVIDENCE = "evidence"
    TOOL_RESULT = "tool_result"
    TURN = "turn"
    NEGATIVE_RESULT = "negative_result"
    PLAN = "plan"
    USER_CORRECTION = "user_correction"


class Authority(str, Enum):
    """内容来源的可信度分级（v1 精简，docs/design.md §6.1）。"""

    SYSTEM = "system"
    USER = "user"
    VERIFIED_API = "verified_api"
    TOOL = "tool"
    WEB = "web"
    MODEL = "model"


class FoldLevel(str, Enum):
    """派生视图层级。

    L0 原文，L1 摘要，L2 要点，L3 指针；
    LQ（quote）为逐字引用片段视图：运行时从原文抽取、非模型改写，
    用于 evidence 类 unit 的折叠与可引用证据。
    """

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    LQ = "quote"


class UnitStatus(str, Enum):
    """unit 生命周期状态。"""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    QUARANTINED = "quarantined"


class SourceType(str, Enum):
    """Source 的类型。"""

    WEB = "web"
    TOOL = "tool"
    USER = "user"
    API = "api"
    FILE = "file"
    MOCK = "mock"


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def digest(content: str) -> str:
    """返回 ``sha256:<hex>`` 形式的内容哈希。"""
    return "sha256:" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def utcnow() -> datetime:
    """当前 UTC 时间（带时区）。"""
    return datetime.now(timezone.utc)


def _canonical(obj: Any) -> str:
    """pydantic 对象的规范 JSON（sort_keys，用于哈希）。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


class Source(BaseModel):
    """内容来源（docs/design.md §6.2）。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    type: SourceType
    uri: str | None = None
    fetched_at: datetime = Field(default_factory=utcnow)
    content_hash: str = Field(min_length=1)
    authority: Authority


class ContextUnit(BaseModel):
    """Typed Context Unit（docs/design.md §6.1）。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    type: UnitType
    content_ref: str = Field(min_length=1)
    source_ref: str | None = None
    authority: Authority
    valid_from: datetime = Field(default_factory=utcnow)
    valid_until: datetime | None = None
    pinned: bool = False
    priority: int = Field(default=0, ge=0)
    token_count: int = Field(default=0, ge=0)
    content_hash: str = Field(min_length=1)
    derived_from: list[str] = Field(default_factory=list)
    status: UnitStatus = UnitStatus.ACTIVE

    @model_validator(mode="after")
    def _check_validity_window(self) -> ContextUnit:
        if self.valid_until is not None and self.valid_until <= self.valid_from:
            raise ValueError("valid_until must be later than valid_from")
        return self

    def is_valid_at(self, at: datetime | None = None) -> bool:
        """在给定时刻（默认当前时刻）是否处于有效窗口内。"""
        at = at or utcnow()
        if at < self.valid_from:
            return False
        if self.valid_until is not None and at > self.valid_until:
            return False
        return True


class Excerpt(BaseModel):
    """原文逐字引用片段（LQ 视图用），带字符偏移。"""

    model_config = ConfigDict(extra="forbid")

    offset: int = Field(ge=0)
    length: int = Field(ge=0)
    text: str = Field(min_length=1)


class DerivedView(BaseModel):
    """unit 在某个折叠层级下的派生视图（docs/design.md §6.3）。"""

    model_config = ConfigDict(extra="forbid")

    unit_id: str = Field(min_length=1)
    level: FoldLevel
    content_ref: str = Field(min_length=1)
    tokens: int = Field(ge=0)
    excerpts: list[Excerpt] | None = None
    created_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _check_excerpts(self) -> DerivedView:
        if self.level is FoldLevel.LQ and not self.excerpts:
            raise ValueError("LQ (quote) view requires at least one excerpt")
        return self


class ManifestEntry(BaseModel):
    """Manifest 中的单条编译记录。"""

    model_config = ConfigDict(extra="forbid")

    unit_id: str = Field(min_length=1)
    level: FoldLevel
    tokens: int = Field(ge=0)
    reason: str = Field(min_length=1)


class DroppedEntry(BaseModel):
    """Manifest 中记录被丢弃 unit 的原因。"""

    model_config = ConfigDict(extra="forbid")

    unit_id: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class Manifest(BaseModel):
    """编译产物（docs/design.md §6.4）。

    ``hash`` 由编译器/持久化层在写入时填充（内容哈希依赖自身字段，见
    :meth:`content_digest`），因此允许为 None。
    """

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1)
    goal: str | None = None
    compiled_at: datetime = Field(default_factory=utcnow)
    budget_tokens: int = Field(ge=0)
    entries: list[ManifestEntry] = Field(default_factory=list)
    dropped: list[DroppedEntry] = Field(default_factory=list)
    pinned_overflow: bool = False
    hash: str | None = None

    @property
    def used_tokens(self) -> int:
        return sum(e.tokens for e in self.entries)

    def content_digest(self) -> str:
        """对除 ``hash`` 外的全部字段计算内容哈希。"""
        payload = self.model_dump(exclude={"hash"}, mode="json")
        return digest(_canonical(payload))

    @model_validator(mode="after")
    def _check_budget(self) -> Manifest:
        if not self.pinned_overflow and self.used_tokens > self.budget_tokens:
            raise ValueError(
                f"used {self.used_tokens} tokens exceeds budget "
                f"{self.budget_tokens} without pinned_overflow"
            )
        return self


class Snapshot(BaseModel):
    """运行快照元信息（docs/design.md §6.5）。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1)
    snapshot_id: str = Field(min_length=1)
    last_event_seq: int = Field(ge=0)
    manifest_hash: str | None = None
    created_at: datetime = Field(default_factory=utcnow)

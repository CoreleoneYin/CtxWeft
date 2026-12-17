"""CtxWeft: Context Lifecycle SDK for long-horizon enterprise agents.

在有限 Token 预算内，管理 Agent 上下文的记录、折叠、恢复、编译与可信写入。
框架无关、库优先，可嵌入 LangGraph / 自研 Agent Loop / 其他 harness。

公开 API 见 docs/design.md §8：
    from ctxweft import CtxWeft, Policy
    ctx = CtxWeft(policy=Policy(), store="sqlite:///ctxweft.db", run_id="run_001")
"""

from ctxweft.facade import CtxWeft
from ctxweft.policy import Policy
from ctxweft.units import (
    Authority,
    ContextUnit,
    DerivedView,
    Excerpt,
    FoldLevel,
    Manifest,
    Snapshot,
    Source,
    SourceType,
    UnitStatus,
    UnitType,
)

__version__ = "0.1.0"

__all__ = [
    "CtxWeft",
    "Policy",
    "Authority",
    "ContextUnit",
    "DerivedView",
    "Excerpt",
    "FoldLevel",
    "Manifest",
    "Snapshot",
    "Source",
    "SourceType",
    "UnitStatus",
    "UnitType",
    "__version__",
]

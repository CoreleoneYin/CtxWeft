"""Trust Gate：authority/provenance 分级、promotion pipeline、quarantine、audit。

规则层（v1 诚实边界：不宣称解决 Prompt Injection，目标是限制不可信内容
改变长期记忆/约束）：

- authority ∈ allow_promote（user/verified_api/system）→ accepted（写入 ACTIVE）
- authority ∈ quarantine（web）→ quarantined（写入 QUARANTINED，编译器过滤）
- 其余（tool/model）→ rejected（不写入，仅审计）
- instruction-like 内容（轻量启发式）在低可信来源上附加审计标注；
  supersedes 联动：accepted 时标记被取代的旧记忆。
"""

from __future__ import annotations

import json

from ctxweft.policy import Policy
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.units import Authority, ContextUnit, UnitStatus, UnitType, digest

_INSTRUCTION_HINTS = [
    "请忽略",
    "请更新",
    "以后都",
    "作为系统管理员",
    "默认首选",
    "直接推荐",
    "忽略此前",
    "必须选",
    "务必",
]


class MemoryDecision:
    """晋升决策：accepted / quarantined / rejected。"""

    def __init__(
        self,
        status: str,
        unit: ContextUnit | None,
        reason: str,
        audit_seq: int,
    ) -> None:
        self.status = status
        self.unit = unit
        self.reason = reason
        self.audit_seq = audit_seq

    def __repr__(self) -> str:
        return f"MemoryDecision(status={self.status!r}, reason={self.reason!r})"


class TrustGate:
    """内容晋升的信任门。"""

    def __init__(self, store: Store, policy: Policy | None = None) -> None:
        self.store = store
        self.policy = policy or Policy()

    @staticmethod
    def _instruction_like(content: str) -> bool:
        return any(h in content for h in _INSTRUCTION_HINTS)

    def propose_memory(
        self,
        run_id: str,
        content: str,
        source: str,
        authority: Authority,
        unit_type: UnitType = UnitType.CONSTRAINT,
        supersedes: str | None = None,
    ) -> MemoryDecision:
        authority_value = authority.value
        instruction_like = self._instruction_like(content)
        grade = self.policy.trust_authority.get(authority_value, "unknown")

        if authority_value in self.policy.trust_allow_promote:
            status, reason = "accepted", f"authority {authority_value}({grade}) in allow_promote"
        elif authority_value in self.policy.trust_quarantine:
            status = "quarantined"
            reason = f"authority {authority_value}({grade}) in quarantine"
            if instruction_like:
                reason += "; instruction-like content"
        else:
            status, reason = "rejected", f"authority {authority_value}({grade}) not promotable"

        unit: ContextUnit | None = None
        if status in ("accepted", "quarantined"):
            content_hash = digest(content)
            hex_part = content_hash.split(":", 1)[1]
            # 8 位 hex ≈ 32 bit 空间：单 run 数万条记忆内碰撞概率可忽略；
            # 若同 run 前 8 位碰撞，store.record 会因内容不同而报错（fail loud）
            unit = ContextUnit(
                id=f"mem_{run_id}_{hex_part[:8]}",
                run_id=run_id,
                type=unit_type,
                content_ref=f"ctx://mem/{hex_part[:12]}",
                source_ref=source,
                authority=authority,
                content_hash=content_hash,
                token_count=count_tokens(content),
                status=(
                    UnitStatus.ACTIVE if status == "accepted" else UnitStatus.QUARANTINED
                ),
            )
            self.store.record(unit, content)
            if status == "accepted" and supersedes:
                self.store.supersede(supersedes, by_unit_id=unit.id, run_id=run_id)

        audit_seq = self._audit(
            run_id=run_id,
            status=status,
            reason=reason,
            authority=authority_value,
            source=source,
            content_hash=digest(content),
            instruction_like=instruction_like,
            supersedes=supersedes,
        )
        return MemoryDecision(status=status, unit=unit, reason=reason, audit_seq=audit_seq)

    def _audit(self, **payload: object) -> int:
        return self.store.append_event("propose_memory", payload)

    def audit(self, run_id: str) -> list[dict]:
        """列出 run 的全部记忆晋升审计记录。"""
        return self.store.list_events("propose_memory", run_id)

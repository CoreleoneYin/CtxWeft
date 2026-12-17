"""policy.py 测试。"""

from ctxweft.policy import Policy
from ctxweft.units import FoldLevel, UnitType


def test_defaults():
    p = Policy()
    assert UnitType.CONSTRAINT in p.pinned_types
    assert UnitType.USER_CORRECTION in p.pinned_types
    assert p.fold_level(UnitType.EVIDENCE) is FoldLevel.LQ
    assert p.fold_level(UnitType.TOOL_RESULT) is FoldLevel.L2
    assert p.fold_level(UnitType.TURN) is FoldLevel.L1
    assert p.is_pinned_type(UnitType.CONSTRAINT)
    assert not p.is_pinned_type(UnitType.EVIDENCE)


def test_unknown_type_falls_back_to_l2():
    assert Policy().fold_level(UnitType.PLAN) is FoldLevel.L2


def test_custom_policy():
    p = Policy(fold={UnitType.EVIDENCE: FoldLevel.L1}, summary_max_chars=200)
    assert p.fold_level(UnitType.EVIDENCE) is FoldLevel.L1
    assert p.summary_max_chars == 200


def test_rejects_extra_fields():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Policy(bogus=1)  # type: ignore[call-arg]

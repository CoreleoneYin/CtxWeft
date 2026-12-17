"""units.py 数据模型测试。"""

from datetime import timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from ctxweft.units import (
    Authority,
    ContextUnit,
    DerivedView,
    Excerpt,
    FoldLevel,
    Manifest,
    ManifestEntry,
    Snapshot,
    Source,
    SourceType,
    UnitStatus,
    UnitType,
    digest,
    utcnow,
)


def make_unit(**overrides: Any) -> ContextUnit:
    base: dict[str, Any] = dict(
        id="u_001",
        run_id="run_001",
        type=UnitType.CONSTRAINT,
        content_ref="s3://ctxweft/u_001.txt",
        source_ref="s_001",
        authority=Authority.USER,
        content_hash=digest("预算≤50万"),
        pinned=True,
        priority=5,
    )
    base.update(overrides)
    return ContextUnit(**base)


def test_digest_is_stable():
    assert digest("abc") == digest("abc")
    assert digest("abc") != digest("abd")
    assert digest("abc").startswith("sha256:")


def test_unit_roundtrip_defaults():
    u = make_unit()
    assert u.type is UnitType.CONSTRAINT
    assert u.status is UnitStatus.ACTIVE
    assert u.valid_until is None
    assert u.derived_from == []


def test_unit_rejects_unknown_type():
    with pytest.raises(ValidationError):
        make_unit(type="bogus")


def test_unit_rejects_bad_authority():
    with pytest.raises(ValidationError):
        make_unit(authority="anonymous")


def test_unit_validity_window():
    start = utcnow()
    u = make_unit(valid_from=start, valid_until=start + timedelta(hours=1))
    assert u.is_valid_at(start)
    assert not u.is_valid_at(start + timedelta(hours=2))
    assert not u.is_valid_at(start - timedelta(minutes=1))


def test_unit_rejects_until_before_from():
    with pytest.raises(ValidationError):
        make_unit(valid_until=utcnow() - timedelta(hours=1))


def test_derived_view():
    v = DerivedView(
        unit_id="u_018",
        level=FoldLevel.L2,
        content_ref="s3://ctxweft/u_018.L2.txt",
        tokens=320,
    )
    assert v.level is FoldLevel.L2
    assert v.tokens == 320


def test_user_correction_unit_type():
    u = make_unit(type=UnitType.USER_CORRECTION)
    assert u.type is UnitType.USER_CORRECTION


def test_quote_view_requires_excerpts():
    with pytest.raises(ValidationError):
        DerivedView(
            unit_id="u_018",
            level=FoldLevel.LQ,
            content_ref="s3://ctxweft/u_018.lq.txt",
            tokens=60,
        )
    v = DerivedView(
        unit_id="u_018",
        level=FoldLevel.LQ,
        content_ref="s3://ctxweft/u_018.lq.txt",
        tokens=60,
        excerpts=[Excerpt(offset=0, length=5, text="必须私有化")],
    )
    assert v.excerpts is not None
    assert v.excerpts[0].text == "必须私有化"


def test_manifest_budget_invariant():
    m = Manifest(
        run_id="run_001",
        budget_tokens=100,
        entries=[
            ManifestEntry(
                unit_id="u_005", level=FoldLevel.L0, tokens=80, reason="pinned constraint"
            )
        ],
    )
    assert m.used_tokens == 80
    with pytest.raises(ValidationError):
        Manifest(
            run_id="run_001",
            budget_tokens=100,
            entries=[
                ManifestEntry(unit_id="u_005", level=FoldLevel.L0, tokens=120, reason="x")
            ],
        )


def test_manifest_overflow_allowed_when_flagged():
    m = Manifest(
        run_id="run_001",
        budget_tokens=100,
        entries=[
            ManifestEntry(
                unit_id="u_005", level=FoldLevel.L0, tokens=120, reason="pinned overflow"
            )
        ],
        pinned_overflow=True,
    )
    assert m.used_tokens == 120


def test_manifest_content_digest_excludes_hash():
    t = utcnow()
    m = Manifest(run_id="run_001", budget_tokens=100, compiled_at=t)
    d1 = m.content_digest()
    assert d1.startswith("sha256:")
    m2 = Manifest(
        run_id="run_001", budget_tokens=100, compiled_at=t, hash="sha256:deadbeef"
    )
    assert m2.content_digest() == d1


def test_manifest_goal_recorded():
    t = utcnow()
    with_goal = Manifest(
        run_id="run_001", budget_tokens=100, compiled_at=t, goal="选择供应商"
    )
    without = Manifest(run_id="run_001", budget_tokens=100, compiled_at=t)
    assert with_goal.goal == "选择供应商"
    assert with_goal.content_digest() != without.content_digest()


def test_source_and_snapshot():
    s = Source(
        id="s_001",
        type=SourceType.WEB,
        uri="https://vendor-a.com/price",
        content_hash=digest("x"),
        authority=Authority.WEB,
    )
    snap = Snapshot(
        run_id="run_001",
        snapshot_id="snap_050",
        last_event_seq=50,
        manifest_hash=digest("m"),
    )
    assert s.authority is Authority.WEB
    assert snap.last_event_seq == 50

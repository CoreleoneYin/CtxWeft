"""store.py 最小原型测试。"""

import pytest

from ctxweft.store import Store
from ctxweft.units import Authority, ContextUnit, UnitType, digest


def make_unit(
    unit_id: str = "u_001",
    run_id: str = "run_001",
    content: str = "预算≤50万",
    **kw,
) -> ContextUnit:
    return ContextUnit(
        id=unit_id,
        run_id=run_id,
        type=UnitType.CONSTRAINT,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.USER,
        content_hash=digest(content),
        pinned=True,
        **kw,
    )


def test_record_roundtrip(tmp_path):
    with Store(tmp_path / "c.db") as s:
        u = make_unit()
        stored, created = s.record(u, "预算≤50万")
        assert created
        assert s.get_unit("u_001") == u
        assert stored == u
        assert s.get_content(digest("预算≤50万")) == "预算≤50万"
        assert s.last_event_seq == 1


def test_record_idempotent(tmp_path):
    with Store(tmp_path / "c.db") as s:
        u = make_unit()
        s.record(u, "预算≤50万")
        again, created = s.record(u, "预算≤50万")
        assert not created
        assert again == u
        assert s.last_event_seq == 1
        assert len(s.list_units("run_001")) == 1


def test_record_rejects_hash_mismatch(tmp_path):
    with Store(tmp_path / "c.db") as s:
        with pytest.raises(ValueError):
            s.record(make_unit(), "不同的内容")


def test_record_rejects_same_id_different_content(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "预算≤50万")
        other = make_unit(content="预算≤60万")  # 同 id，不同内容
        with pytest.raises(ValueError):
            s.record(other, "预算≤60万")


def test_list_units_ordered_and_scoped(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(unit_id="u_1", run_id="r1", content="c1"), "c1")
        s.record(make_unit(unit_id="u_2", run_id="r1", content="c2"), "c2")
        s.record(make_unit(unit_id="u_3", run_id="r2", content="c3"), "c3")
        assert [u.id for u in s.list_units("r1")] == ["u_1", "u_2"]
        assert [u.id for u in s.list_units("r2")] == ["u_3"]


def test_persistence_across_reopen(tmp_path):
    path = tmp_path / "c.db"
    with Store(path) as s:
        s.record(make_unit(), "预算≤50万")
    with Store(path) as s2:
        assert s2.get_unit("u_001") is not None
        assert s2.last_event_seq == 1

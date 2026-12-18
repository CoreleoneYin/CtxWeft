"""store.py 有效期 / supersedes 测试。"""

from datetime import timedelta

from ctxweft.store import Store
from ctxweft.units import Authority, ContextUnit, UnitStatus, UnitType, digest, utcnow


def make_unit(
    unit_id: str = "u_001",
    content: str = "内容A",
    run_id: str = "run_001",
    **kw,
) -> ContextUnit:
    return ContextUnit(
        id=unit_id,
        run_id=run_id,
        type=UnitType.CONSTRAINT,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.USER,
        content_hash=digest(content),
        **kw,
    )


def test_expire_sets_status_and_window(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "内容A")
        before = s.last_event_seq
        u = s.expire("u_001")
        assert u.status is UnitStatus.EXPIRED
        assert u.valid_until is not None and u.valid_until <= utcnow()
        assert not u.is_valid_at()
        assert s.last_event_seq == before + 1
        assert "u_001" not in [x.id for x in s.list_active_units("run_001")]


def test_supersede_sets_status(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "内容A")
        s.record(make_unit(unit_id="u_002", content="内容B"), "内容B")
        u = s.supersede("u_001", by_unit_id="u_002")
        assert u.status is UnitStatus.SUPERSEDED
        assert [x.id for x in s.list_active_units("run_001")] == ["u_002"]


def test_supersede_rejects_cross_run(tmp_path):
    import pytest

    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(unit_id="u_a", run_id="ra", content="内容A"), "内容A")
        s.record(make_unit(unit_id="u_b", run_id="rb", content="内容B"), "内容B")
        with pytest.raises(ValueError):
            s.supersede("u_a", by_unit_id="u_b")
        with pytest.raises(ValueError):
            s.supersede("u_a", run_id="other")
        # 未受影响
        assert s.get_unit("u_a").status is UnitStatus.ACTIVE  # type: ignore[union-attr]


def test_supersede_run_id_check_ok(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "内容A")
        s.record(make_unit(unit_id="u_002", content="内容B"), "内容B")
        u = s.supersede("u_001", by_unit_id="u_002", run_id="run_001")
        assert u.status is UnitStatus.SUPERSEDED


def test_active_units_filters_expired_window(tmp_path):
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "内容A")
        s.record(
            make_unit(
                unit_id="u_003",
                content="内容C",
                valid_from=utcnow() - timedelta(hours=2),
                valid_until=utcnow() - timedelta(hours=1),
            ),
            "内容C",
        )
        active = s.list_active_units("run_001")
        assert [u.id for u in active] == ["u_001"]


def test_expire_unknown_raises(tmp_path):
    import pytest

    with Store(tmp_path / "c.db") as s:
        with pytest.raises(KeyError):
            s.expire("u_nope")


def test_expire_then_record_same_id_rejected(tmp_path):
    """过期后同 id 再写入：内容相同可幂等返回；不同内容仍拒绝。"""
    with Store(tmp_path / "c.db") as s:
        s.record(make_unit(), "内容A")
        s.expire("u_001")
        again, created = s.record(make_unit(), "内容A")
        assert not created
        assert again.status is UnitStatus.EXPIRED
        import pytest

        with pytest.raises(ValueError):
            s.record(make_unit(content="内容A改"), "内容A改")

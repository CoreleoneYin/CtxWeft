"""store.py 派生视图与 Manifest 测试。"""

from typing import Any

from ctxweft.store import Store
from ctxweft.units import (
    Authority,
    ContextUnit,
    DerivedView,
    Excerpt,
    FoldLevel,
    Manifest,
    ManifestEntry,
    UnitType,
    digest,
)


def make_view(**kw: Any) -> DerivedView:
    base: dict[str, Any] = dict(
        unit_id="u_018",
        level=FoldLevel.L2,
        content_ref="ctx://view/u_018/L2",
        tokens=60,
    )
    base.update(kw)
    return DerivedView(**base)


def record_unit(s: Store, unit_id: str = "u_018") -> ContextUnit:
    content = f"{unit_id} 的原文内容"
    unit = ContextUnit(
        id=unit_id,
        run_id="run_001",
        type=UnitType.EVIDENCE,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.WEB,
        content_hash=digest(content),
    )
    s.record(unit, content)
    return unit


def test_view_roundtrip(tmp_path):
    with Store(tmp_path / "c.db") as s:
        record_unit(s)
        v = make_view()
        s.save_view(v, "要点：必须私有化，报价 40 万。")
        got = s.get_view("u_018", FoldLevel.L2)
        assert got == v
        assert s.get_view_content("u_018", FoldLevel.L2) == "要点：必须私有化，报价 40 万。"
        assert s.last_event_seq == 2  # record + fold_view


def test_view_replaced_on_refold(tmp_path):
    with Store(tmp_path / "c.db") as s:
        record_unit(s)
        s.save_view(make_view(tokens=60), "要点 v1")
        s.save_view(make_view(tokens=80), "要点 v2 更长一些")
        got = s.get_view("u_018", FoldLevel.L2)
        assert got is not None and got.tokens == 80
        assert s.get_view_content("u_018", FoldLevel.L2) == "要点 v2 更长一些"
        assert len(s.list_views("u_018")) == 1


def test_view_excerpts_roundtrip(tmp_path):
    with Store(tmp_path / "c.db") as s:
        record_unit(s)
        v = make_view(
            level=FoldLevel.LQ,
            tokens=30,
            excerpts=[Excerpt(offset=0, length=5, text="必须私有化")],
        )
        s.save_view(v, "必须私有化")
        got = s.get_view("u_018", FoldLevel.LQ)
        assert got is not None and got.excerpts is not None
        assert got.excerpts[0].text == "必须私有化"
        assert got.excerpts[0].offset == 0


def test_list_views_multiple_levels(tmp_path):
    with Store(tmp_path / "c.db") as s:
        record_unit(s)
        s.save_view(make_view(level=FoldLevel.L1), "摘要 v1")
        s.save_view(make_view(level=FoldLevel.L2), "要点 v2")
        levels = {v.level for v in s.list_views("u_018")}
        assert levels == {FoldLevel.L1, FoldLevel.L2}


def test_manifest_roundtrip(tmp_path):
    with Store(tmp_path / "c.db") as s:
        m = Manifest(
            run_id="run_001",
            budget_tokens=12000,
            goal="选择供应商",
            entries=[
                ManifestEntry(
                    unit_id="u_005", level=FoldLevel.L0, tokens=80, reason="pinned constraint"
                )
            ],
        )
        h = s.save_manifest(m)
        assert h.startswith("sha256:")
        got = s.get_manifest(h)
        assert got is not None
        assert got == m
        assert s.last_manifest("run_001") == m
        # 幂等：内容相同则哈希相同
        assert s.save_manifest(m) == h


def test_manifest_content_hash_key(tmp_path):
    with Store(tmp_path / "c.db") as s:
        m1 = Manifest(run_id="r", budget_tokens=100)
        m2 = Manifest(run_id="r", budget_tokens=100, goal="不同 goal")
        h1, h2 = s.save_manifest(m1), s.save_manifest(m2)
        assert h1 != h2
        assert s.get_manifest(h1).hash == h1  # type: ignore[union-attr]
        # last_manifest 应为最近保存的 m2（created_at 更晚）
        assert s.last_manifest("r") == m2


def test_digest_helper_consistency():
    assert digest("x") == digest("x")

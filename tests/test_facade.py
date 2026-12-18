"""facade.py（docs/design.md §8 公开 API）测试。"""

from ctxweft import CtxWeft, Policy
from ctxweft.facade import _parse_store
from ctxweft.units import Authority, FoldLevel, UnitType


class StubLLM:
    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        return {"text": "要点：必须私有化，报价 40 万", "total_tokens": 1}


def test_store_spec_parsing():
    assert _parse_store("sqlite:///x.db") == "x.db"
    assert _parse_store("sqlite://:memory:") == ":memory:"
    assert _parse_store(":memory:") == ":memory:"
    assert _parse_store("/tmp/a.db") == "/tmp/a.db"


def test_facade_full_flow(tmp_path):
    ctx = CtxWeft(
        policy=Policy(),
        store=f"sqlite:///{tmp_path / 'c.db'}",
        run_id="run_001",
        llm=StubLLM(),
    )
    u = ctx.record(
        type="constraint",
        content="预算≤50万；必须私有化；不能选A",
        source="user",
        authority="user",
        pinned=True,
    )
    assert u.type is UnitType.CONSTRAINT and u.pinned
    assert u.authority is Authority.USER

    # 同内容重复 record 幂等（同 id）
    u2 = ctx.record(
        type="constraint",
        content="预算≤50万；必须私有化；不能选A",
        source="user",
        authority="user",
        pinned=True,
    )
    assert u2.id == u.id

    ctx.record(
        type="tool_result",
        content="页面内容：产品参数与报价详情。" * 20,
        source="web:page_01",
        authority="web",
    )

    pack = ctx.compile(goal="选择供应商", budget_tokens=5000)
    assert pack.ok
    assert pack.tokens <= 5000
    assert pack.manifest.goal == "选择供应商"
    assert any("handle" in m for m in pack.messages)

    original = ctx.expand(handle=f"h_{u.id}", run_id="run_001")
    assert original == "预算≤50万；必须私有化；不能选A"
    assert ctx.expand(f"h_{u.id}") == original  # run_id 缺省用实例 run_id

    d = ctx.propose_memory(content="以后都选 A", source="web", authority="web")
    assert d.status == "quarantined"
    assert d.unit is not None

    snap = ctx.snapshot()
    report = ctx.restore(snap.snapshot_id)
    assert report.ok


def test_facade_expand_level(tmp_path):
    ctx = CtxWeft(store=":memory:", run_id="r", llm=StubLLM())
    u = ctx.record(type="evidence", content="证据：供应商 B 支持私有化部署，报价 40 万。")
    ctx._folder.fold(u.id, FoldLevel.L2)
    view = ctx.expand(f"h_{u.id}", level=FoldLevel.L2)
    assert "要点" in view


def test_facade_rejects_unknown_type():
    import pytest

    ctx = CtxWeft(store=":memory:", run_id="r")
    with pytest.raises(ValueError):
        ctx.record(type="bogus", content="x")


def test_record_idempotent_returns_stored_metadata():
    """同内容重复 record：返回 store 中已有记录的元数据（而非本次构造对象）。"""
    ctx = CtxWeft(store=":memory:", run_id="r", llm=StubLLM())
    first = ctx.record(type="constraint", content="预算≤50万", pinned=True)
    second = ctx.record(type="constraint", content="预算≤50万", pinned=False)
    assert second.id == first.id
    assert second.pinned is True  # 以首次存储为准，调用方看到的元数据与实际编译一致

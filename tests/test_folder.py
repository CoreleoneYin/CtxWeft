"""folder.py 折叠/展开测试（LLM 用 stub）。"""

import pytest

from ctxweft.folder import Folder, handle_for, parse_handle
from ctxweft.policy import Policy
from ctxweft.store import Store
from ctxweft.units import (
    Authority,
    ContextUnit,
    FoldLevel,
    UnitType,
    digest,
)

ORIGINAL = "要求：必须私有化部署。预算不超过50万元。不能选择供应商A。报价见各厂商页面。"


class StubLLM:
    """返回固定输出的 stub：摘要/要点/引用三种 prompt 各配一条固定回复。"""

    def __init__(self, summary: str = "摘要文本", points: str = "- 要点A\n- 要点B", quotes: str = "") -> None:
        self.summary = summary
        self.points = points
        self.quotes = quotes or "必须私有化部署\n预算不超过50万元"

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        prompt = messages[-1]["content"]
        if "逐字摘录" in prompt:
            text = self.quotes
        elif "关键要点" in prompt:
            text = self.points
        else:
            text = self.summary
        return {"text": text, "total_tokens": 10}


def make_store(tmp_path) -> Store:
    return Store(tmp_path / "f.db")


def record_constraint(store: Store, unit_id: str = "u_001") -> ContextUnit:
    unit = ContextUnit(
        id=unit_id,
        run_id="run_001",
        type=UnitType.CONSTRAINT,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.USER,
        content_hash=digest(ORIGINAL),
        pinned=True,
    )
    store.record(unit, ORIGINAL)
    return unit


def test_handle_roundtrip():
    assert handle_for("u_018") == "h_u_018"
    assert parse_handle("h_u_018") == "u_018"
    with pytest.raises(ValueError):
        parse_handle("u_018")


def test_fold_l0_returns_original(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s)
        v = f.fold("u_001", FoldLevel.L0)
        assert s.get_view_content("u_001", FoldLevel.L0) == ORIGINAL
        assert v.tokens > 0


def test_fold_l3_pointer_needs_no_llm(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=None)
        v = f.fold("u_001", FoldLevel.L3)
        pointer = s.get_view_content("u_001", FoldLevel.L3)
        assert pointer is not None and "handle" in pointer
        assert v.excerpts is None


def test_fold_l1_requires_llm(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=None)
        with pytest.raises(RuntimeError):
            f.fold("u_001", FoldLevel.L1)


def test_fold_l2_points(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=StubLLM())
        v = f.fold("u_001", FoldLevel.L2)
        assert s.get_view_content("u_001", FoldLevel.L2) == "- 要点A\n- 要点B"
        assert v.tokens > 0


def test_fold_lq_excerpts_locate_verbatim(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=StubLLM())
        v = f.fold("u_001", FoldLevel.LQ)
        assert v.excerpts is not None and len(v.excerpts) == 2
        for e in v.excerpts:
            assert ORIGINAL[e.offset : e.offset + e.length] == e.text


def test_fold_lq_preserves_leading_digits(tmp_path):
    """引用片段以数字开头（如「50万元预算」）不得被误删。"""
    original = "报价信息：50万元预算上限，60万元为超预算方案。"
    with make_store(tmp_path) as s:
        s.record(
            ContextUnit(
                id="u_dig",
                run_id="run_001",
                type=UnitType.EVIDENCE,
                content_ref="ctx://u_dig",
                authority=Authority.WEB,
                content_hash=digest(original),
            ),
            original,
        )
        f = Folder(s, llm=StubLLM(quotes="50万元预算上限\n1. 60万元为超预算方案"))
        v = f.fold("u_dig", FoldLevel.LQ)
        assert v.excerpts is not None
        texts = [e.text for e in v.excerpts]
        assert "50万元预算上限" in texts  # 数字开头被完整保留
        assert "60万元为超预算方案" in texts  # 编号前缀被剥离、数字保留
        for e in v.excerpts:
            assert original[e.offset : e.offset + e.length] == e.text


def test_fold_lq_no_verbatim_match_fails(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=StubLLM(quotes="这是改写后的内容"))
        with pytest.raises(ValueError):
            f.fold("u_001", FoldLevel.LQ)


def test_pinned_constraint_recoverable_after_fold(tmp_path):
    """pinned 约束折叠后，原文必须仍可通过 handle 精确恢复。"""
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=StubLLM())
        f.fold("u_001", FoldLevel.L1)
        f.fold("u_001", FoldLevel.L2)
        assert f.expand(handle_for("u_001"), "run_001") == ORIGINAL
        assert f.expand(handle_for("u_001"), "run_001", FoldLevel.L1) == "摘要文本"


def test_expand_view_level(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s, llm=StubLLM())
        f.fold("u_001", FoldLevel.L2)
        assert f.expand("h_u_001", "run_001", FoldLevel.L2) == "- 要点A\n- 要点B"


def test_expand_run_id_mismatch(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s)
        with pytest.raises(KeyError):
            f.expand("h_u_001", "other_run")


def test_expand_unknown_handle(tmp_path):
    with make_store(tmp_path) as s:
        f = Folder(s)
        with pytest.raises(KeyError):
            f.expand("h_nope", "run_001")


def test_expand_missing_view_level(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        f = Folder(s)
        with pytest.raises(KeyError):
            f.expand("h_u_001", "run_001", FoldLevel.L2)


def test_fold_unknown_unit(tmp_path):
    with make_store(tmp_path) as s:
        f = Folder(s)
        with pytest.raises(KeyError):
            f.fold("u_nope", FoldLevel.L2)


def test_fold_unit_by_policy(tmp_path):
    with make_store(tmp_path) as s:
        record_constraint(s)
        p = Policy(fold={UnitType.CONSTRAINT: FoldLevel.L1})
        f = Folder(s, llm=StubLLM(), policy=p)
        v = f.fold_unit_by_policy("u_001")
        assert v.level is FoldLevel.L1

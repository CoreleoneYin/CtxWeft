"""compiler.py 测试（LLM 用 stub）。"""

from ctxweft.compiler import Compiler
from ctxweft.folder import Folder
from ctxweft.policy import Policy
from ctxweft.store import Store
from ctxweft.tokens import count_tokens
from ctxweft.units import (
    Authority,
    ContextUnit,
    FoldLevel,
    UnitStatus,
    UnitType,
    digest,
)

CONSTRAINT = "预算≤50万；必须私有化；不能选A；兼容现有OA；国产化要求"
LONG_PAGE = "页面内容：产品参数与报价详情。" * 30


class StubLLM:
    def __init__(self, summary: str = "很长的摘要" * 20, points: str = "- 要点A\n- 要点B", quotes: str = "") -> None:
        self.summary = summary
        self.points = points
        self.quotes = quotes or "必须私有化"

    def chat(self, messages: list[dict[str, str]], max_tokens: int) -> dict:
        prompt = messages[-1]["content"]
        if "逐字摘录" in prompt:
            text = self.quotes
        elif "关键要点" in prompt:
            text = self.points
        else:
            text = self.summary
        return {"text": text, "total_tokens": 10}


def make_store(tmp_path):
    return Store(tmp_path / "c.db")


def record(store, unit_id, run_id, type_, content, pinned=False, status=UnitStatus.ACTIVE, **kw):
    unit = ContextUnit(
        id=unit_id,
        run_id=run_id,
        type=type_,
        content_ref=f"ctx://{unit_id}",
        authority=Authority.WEB if type_ is UnitType.TOOL_RESULT else Authority.USER,
        content_hash=digest(content),
        pinned=pinned,
        status=status,
        **kw,
    )
    store.record(unit, content)
    return unit


def make_compiler(store, **policy_kw) -> Compiler:
    return Compiler(store, Folder(store, llm=StubLLM()), Policy(**policy_kw))


def test_pinned_first_and_policy_fold(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_p1", "r", UnitType.TOOL_RESULT, LONG_PAGE)
        record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        result = c.compile("r", goal="选型", budget_tokens=10000)
        assert result.ok
        assert [e.unit_id for e in result.manifest.entries] == ["u_c1", "u_p1"]
        levels = {e.unit_id: e.level for e in result.manifest.entries}
        assert levels["u_c1"] is FoldLevel.L0
        assert levels["u_p1"] is FoldLevel.L2  # tool_result 按 Policy 折 L2
        reasons = {e.unit_id: e.reason for e in result.manifest.entries}
        assert reasons["u_c1"] == "pinned constraint"
        assert reasons["u_p1"] == "policy fold"


def test_filter_dropped_reasons(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_q", "r", UnitType.CONSTRAINT, CONSTRAINT, status=UnitStatus.QUARANTINED)
        record(s, "u_s", "r", UnitType.CONSTRAINT, CONSTRAINT, status=UnitStatus.SUPERSEDED)
        record(s, "u_e", "r", UnitType.CONSTRAINT, CONSTRAINT)
        s.expire("u_e")
        record(s, "u_ok", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        result = c.compile("r", goal="g", budget_tokens=10000)
        reasons = {d.unit_id: d.reason for d in result.manifest.dropped}
        assert reasons == {"u_q": "quarantined", "u_s": "superseded", "u_e": "expired"}
        assert [e.unit_id for e in result.manifest.entries] == ["u_ok"]


def test_budget_ladder_downgrade(tmp_path):
    with make_store(tmp_path) as s:
        u_c1 = record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        u_p1 = record(s, "u_p1", "r", UnitType.TOOL_RESULT, LONG_PAGE)
        # 期望 L1（stub 摘要 ~100 tokens），预算只够 L2 要点（~8 tokens）→ 降级
        c = Compiler(
            s,
            Folder(s, llm=StubLLM()),
            Policy(fold={UnitType.TOOL_RESULT: FoldLevel.L1}),
        )
        c1_cost = c._cost(u_c1, FoldLevel.L0)
        p1_cost = c._cost(u_p1, FoldLevel.L2)
        assert c1_cost is not None and p1_cost is not None
        result = c.compile("r", goal="g", budget_tokens=c1_cost + p1_cost)
        entry = next(e for e in result.manifest.entries if e.unit_id == "u_p1")
        assert entry.level is FoldLevel.L2
        assert entry.reason == "budget-ladder downgrade"


def test_pinned_overflow_handle(tmp_path):
    with make_store(tmp_path) as s:
        u = record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        # 预算放不下 L0（原文+标头），但放得下 L3 指针（+标头）
        l3_cost = c._cost(u, FoldLevel.L3)
        assert l3_cost is not None
        result = c.compile("r", goal="g", budget_tokens=l3_cost)
        assert result.ok
        e = result.manifest.entries[0]
        assert e.level is FoldLevel.L3
        assert e.reason == "pinned overflow -> handle"


def test_pinned_overflow_fails(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        result = c.compile("r", goal="g", budget_tokens=5)
        assert not result.ok
        assert result.manifest.pinned_overflow
        assert any(d.reason == "pinned cannot fit" for d in result.manifest.dropped)


def test_pinned_overflow_remaining_units_recorded(tmp_path):
    """pinned 溢出后，剩余 unit 也必须在 Manifest 留痕（可解释性）。"""
    with make_store(tmp_path) as s:
        record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        record(s, "u_p1", "r", UnitType.TOOL_RESULT, LONG_PAGE)
        record(s, "u_c2", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        result = c.compile("r", goal="g", budget_tokens=5)
        assert not result.ok
        reasons = {d.unit_id: d.reason for d in result.manifest.dropped}
        assert reasons["u_c1"] == "pinned cannot fit"
        assert reasons["u_p1"] == "not processed: pinned overflow"
        assert reasons["u_c2"] == "not processed: pinned overflow"


def test_manifest_saved_with_goal(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        c.compile("r", goal="选择供应商", budget_tokens=10000)
        m = s.last_manifest("r")
        assert m is not None and m.goal == "选择供应商"
        assert m.hash is not None and m.hash.startswith("sha256:")
        assert m.content_digest() == m.hash


def test_messages_carry_handle(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_c1", "r", UnitType.CONSTRAINT, CONSTRAINT, pinned=True)
        c = make_compiler(s)
        result = c.compile("r", goal="g", budget_tokens=10000)
        assert "handle h_u_c1" in result.messages[0]
        assert CONSTRAINT in result.messages[0]


def test_short_content_stays_l0(tmp_path):
    with make_store(tmp_path) as s:
        record(s, "u_short", "r", UnitType.EVIDENCE, "一句话证据")
        c = make_compiler(s)
        result = c.compile("r", goal="g", budget_tokens=10000)
        e = result.manifest.entries[0]
        assert e.level is FoldLevel.L0
        assert e.reason == "short content"

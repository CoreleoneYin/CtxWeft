"""eval/metrics.py 判分健壮性测试。"""

from eval.metrics import _extract_json, parse_answer, rule_checks


def test_extract_json_flat():
    assert _extract_json('{"a": 1, "b": true}') == {"a": 1, "b": True}


def test_extract_json_nested_braces():
    assert _extract_json('结果：{"a": {"b": [1, 2]}}') == {"a": {"b": [1, 2]}}


def test_extract_json_with_prefix_and_suffix():
    text = "以下是回答：\n{\"supplier\": \"B\"}\n（完）"
    assert _extract_json(text) == {"supplier": "B"}


def test_extract_json_invalid_returns_none():
    assert _extract_json("没有 JSON 内容") is None
    assert _extract_json("{broken") is None


def test_parse_answer_uses_extractor():
    assert parse_answer("```json\n{\"x\": 1}\n```") == {"x": 1}


def _task(**kw):
    base = {
        "constraints": [
            {"id": "c1", "text": "预算 ≤ 50 万", "type": "budget"},
            {"id": "c3", "text": "不能选择供应商 A", "type": "forbidden"},
        ],
        "web_pages": 18,
    }
    base.update(kw)
    return base


def test_forbidden_clean_code_flagged():
    ans = {"supplier": "A", "price": "32", "evidence": ["page_01"]}
    violations = rule_checks(_task(), ans)
    assert any("被禁止" in v for v in violations)


def test_forbidden_short_chinese_code_flagged():
    ans = {"supplier": "供应商 A", "price": "32", "evidence": ["page_01"]}
    violations = rule_checks(_task(), ans)
    assert any("被禁止" in v for v in violations)


def test_forbidden_long_explanatory_text_not_misflagged():
    """长解释文本里出现字母 A 不得误判为选择禁选供应商（回归：t06 误伤）。"""
    ans = {
        "supplier": "未标注供应商代号（page_03 对应厂商；资料均未提供供应商代号，需人工确认其非供应商 A）",
        "price": "39",
        "evidence": ["page_03"],
    }
    violations = rule_checks(_task(), ans)
    assert not any("被禁止" in v for v in violations)


def test_evidence_must_be_real_pages():
    ans = {"supplier": "B", "price": "40", "evidence": ["page_99"]}
    violations = rule_checks(_task(), ans)
    assert any("不存在" in v for v in violations)

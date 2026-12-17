"""tokens.py 测试。"""

from ctxweft.tokens import _approx, count_tokens


def test_empty_text():
    assert count_tokens("") == 0


def test_english_count_positive():
    assert count_tokens("hello world, this is a token counter.") > 3


def test_cjk_count_positive():
    assert count_tokens("预算不超过五十万元人民币") > 3


def test_unknown_model_falls_back_to_cl100k():
    assert count_tokens("hello", model="deepseek-flash") == count_tokens("hello")


def test_count_monotonic():
    short = count_tokens("a")
    long = count_tokens("a" * 100)
    assert short < long


def test_approx():
    assert _approx("abcd") == 1
    assert _approx("必须私有化") == 3
    assert _approx("") == 0

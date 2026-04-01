from app.plagiarism.llm_only.textutil import truncate_to_sentences


def test_truncate_noop_short():
    s = "短文本"
    out, trunc = truncate_to_sentences(s, 100)
    assert out == s
    assert trunc is False


def test_truncate_by_sentence():
    long = "第一句。" + "第二句！" + "x" * 5000
    out, trunc = truncate_to_sentences(long, 20)
    assert trunc is True
    assert "第一句" in out
    assert len(out) <= 20 or out == "第一句。"


def test_truncate_hard_when_no_delimiter():
    s = "a" * 100
    out, trunc = truncate_to_sentences(s, 30)
    assert trunc is True
    assert len(out) <= 30

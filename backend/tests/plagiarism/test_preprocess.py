import pytest
from io import BytesIO
from pathlib import Path

from app.plagiarism.preprocess import DocumentParser, Sentence, SentenceType
from app.plagiarism.preprocess.sentence_splitter import split_into_sentences, is_mostly_cjk


def test_sentence_model_has_required_fields():
    s = Sentence(text="hello", position=0, type="body", paper_id="1")
    assert s.text == "hello"
    assert s.position == 0
    assert s.type == "body"
    assert s.paper_id == "1"


def test_split_into_sentences_chinese():
    text = "这是第一句。这是第二句！第三句？"
    out = split_into_sentences(text)
    assert len(out) >= 2
    assert "第一句" in out[0] or "第一句" in "".join(out)


def test_split_into_sentences_english():
    text = "First sentence. Second sentence."
    out = split_into_sentences(text)
    assert len(out) >= 1


def test_is_mostly_cjk():
    assert is_mostly_cjk("中文内容") is True
    assert is_mostly_cjk("English only") is False


def test_parser_parse_from_bytes_docx():
    from docx import Document
    doc = Document()
    doc.add_paragraph("第一段。第二段。")
    doc.add_paragraph("Another paragraph.")
    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    content = buf.read()
    parser = DocumentParser()
    sentences = parser.parse_from_bytes(content, "test.docx", paper_id="p1")
    assert len(sentences) >= 1
    for s in sentences:
        assert hasattr(s, "text")
        assert hasattr(s, "position")
        assert hasattr(s, "type")
        assert s.paper_id == "p1"
        assert s.type in ("body", "reference", "formula", "footnote", "code")


def test_parser_body_sentences():
    from app.plagiarism.preprocess.models import Sentence
    all_s = [
        Sentence(text="a", position=0, type="body", paper_id="1"),
        Sentence(text="b", position=1, type="reference", paper_id="1"),
    ]
    parser = DocumentParser()
    body = parser.body_sentences(all_s)
    assert len(body) == 1
    assert body[0].text == "a"

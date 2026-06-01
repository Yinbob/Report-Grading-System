import pytest

from app.config import settings
from app.plagiarism.llm_judge.models import JudgementResult
from app.plagiarism.llm_only import pipeline as llm_only_pipeline


def test_llm_only_zero_cap_sends_full_text(monkeypatch):
    long = "句。" * 3000

    class FakeJudge:
        def __init__(self, llm_client=None, **kwargs):
            pass

        def judge(self, source, target, mode="quick_screen"):
            FakeJudge.last_source_len = len(source)
            FakeJudge.last_target_len = len(target)
            return JudgementResult(
                similarity_score=0.0,
                reasoning="",
                verdict="coincidence",
                key_matches=[],
            )

    monkeypatch.setattr(llm_only_pipeline, "LLMJudge", FakeJudge)
    monkeypatch.setattr(settings, "PLAGIARISM_LLM_ONLY_MAX_CHARS_PER_DOC", 0, raising=False)

    class DummyClient:
        model = "dummy"

    results, meta = llm_only_pipeline.run_llm_only_pipeline(
        long,
        [{"doc_id": "1", "filename": "a.doc", "text": long}],
        DummyClient(),  # type: ignore[arg-type]
    )
    assert meta.get("truncated_max_chars") is None
    assert meta.get("source_truncated") is False
    assert results[0].get("llm_only_truncated") is None
    assert FakeJudge.last_source_len == len(long)
    assert FakeJudge.last_target_len == len(long)


def test_llm_only_positive_cap_truncates(monkeypatch):
    body = "一二三四五。" * 200

    class FakeJudge:
        def __init__(self, llm_client=None, **kwargs):
            pass

        def judge(self, source, target, mode="quick_screen"):
            FakeJudge.last_source_len = len(source)
            return JudgementResult(
                similarity_score=0.0,
                reasoning="",
                verdict="coincidence",
                key_matches=[],
            )

    monkeypatch.setattr(llm_only_pipeline, "LLMJudge", FakeJudge)
    monkeypatch.setattr(settings, "PLAGIARISM_LLM_ONLY_MAX_CHARS_PER_DOC", 500, raising=False)

    class DummyClient:
        model = "dummy"

    results, meta = llm_only_pipeline.run_llm_only_pipeline(
        body,
        [{"doc_id": "1", "filename": "a.doc", "text": body}],
        DummyClient(),  # type: ignore[arg-type]
    )
    assert meta.get("truncated_max_chars") == 500
    assert meta.get("source_truncated") is True
    assert results[0].get("llm_only_truncated") is True
    assert FakeJudge.last_source_len < len(body)

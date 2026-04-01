import pytest
from app.plagiarism.llm_judge import LLMJudge, JudgementResult


def test_judgement_result_model():
    r = JudgementResult(similarity_score=0.8, reasoning="理由", key_matches=["a"], verdict="paraphrase")
    assert r.verdict == "paraphrase"


@pytest.mark.skipif(True, reason="requires DashScope API key")
def test_llm_judge_judge():
    judge = LLMJudge()
    r = judge.judge("源文本", "目标文本", mode="final_review")
    assert isinstance(r, JudgementResult)

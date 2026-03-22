import pytest
from app.plagiarism.reranker import RerankerService, RerankResult


@pytest.mark.skipif(True, reason="requires reranker model")
def test_reranker_rerank():
    svc = RerankerService()
    results = svc.rerank("查询文本", ["候选1", "候选2"])
    assert isinstance(results, list)
    for r in results:
        assert isinstance(r, RerankResult)
        assert 0 <= r.score <= 1

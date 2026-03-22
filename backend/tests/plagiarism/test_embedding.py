import pytest
from app.plagiarism.embedding import EmbeddingService


@pytest.mark.skipif(True, reason="requires sentence-transformers and model")
def test_embedding_encode():
    svc = EmbeddingService(batch_size=2)
    vecs = svc.encode(["hello world", "world hello"])
    assert vecs.shape[0] == 2
    assert vecs.shape[1] == 1024

import pytest
import numpy as np
from app.plagiarism.vector_index import VectorIndex, SearchResult


@pytest.mark.skipif(True, reason="requires Milvus")
def test_vector_index_search():
    vi = VectorIndex()
    q = np.random.randn(1024).astype(np.float32)
    q /= np.linalg.norm(q)
    results = vi.search(q, top_k=5)
    assert isinstance(results, list)

import pytest

pytest.importorskip("faiss")

import numpy as np
from app.plagiarism.vector_index import VectorIndex, SearchResult

pytestmark = pytest.mark.native_index


def test_vector_index_search():
    vi = VectorIndex()
    q = np.random.randn(1024).astype(np.float32)
    q /= np.linalg.norm(q)
    results = vi.search(q, top_k=5)
    assert isinstance(results, list)

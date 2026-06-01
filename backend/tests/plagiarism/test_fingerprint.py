from unittest.mock import MagicMock

import pytest

pytest.importorskip("jieba")

from app.plagiarism.preprocess.models import Sentence
from app.plagiarism.fingerprint import FingerprintIndex

pytestmark = pytest.mark.native_index


def test_fingerprint_index_body_text():
    sentences = [
        Sentence(text="Hello world.", position=0, type="body", paper_id="1"),
        Sentence(text="Ref list.", position=1, type="reference", paper_id="1"),
    ]
    fp = FingerprintIndex(MagicMock())
    text = fp._body_text(sentences)
    assert "Hello world" in text
    assert "Ref list" not in text


@pytest.mark.skipif(True, reason="requires Redis")
def test_fingerprint_batch_index_and_search():
    fp = FingerprintIndex(MagicMock())
    sentences = [
        Sentence(text="Some content for hashing.", position=0, type="body", paper_id="p1"),
    ]
    fp.batch_index("p1", sentences)
    doc_simhash = fp.get_simhash_for_doc(sentences)
    candidates = fp.search(doc_simhash, threshold=5)
    assert "p1" in candidates
    fp.delete_paper("p1")

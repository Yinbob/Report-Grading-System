from typing import List, Optional

import numpy as np
from app.config import settings
from app.plagiarism.exceptions import VectorIndexError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer

logger = get_plagiarism_logger("embedding")

_model = None


def _get_model():
    global _model
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer(
                settings.PLAGIARISM_BGE_MODEL,
                device="cuda" if __import__("torch").cuda.is_available() else "cpu",
            )
        except Exception as e:
            raise VectorIndexError(f"加载 BGE 模型失败: {e}", cause=e)
    return _model


class EmbeddingService:
    def __init__(self, batch_size: Optional[int] = None):
        self.batch_size = batch_size or settings.PLAGIARISM_EMBEDDING_BATCH_SIZE

    def encode(self, texts: List[str]) -> np.ndarray:
        if not texts:
            return np.array([], dtype=np.float32).reshape(0, settings.PLAGIARISM_MILVUS_DIM)
        with layer_timer(logger, "embedding_encode", {"n": len(texts)}):
            model = _get_model()
            vecs = model.encode(
                texts,
                batch_size=self.batch_size,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
            return np.asarray(vecs, dtype=np.float32)

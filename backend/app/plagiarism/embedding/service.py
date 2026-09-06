from typing import List, Optional, Tuple

import numpy as np
from app.config import settings
from app.plagiarism.exceptions import VectorIndexError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer

logger = get_plagiarism_logger("embedding")

_model = None
_model_2 = None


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


def _get_model_2():
    global _model_2
    if _model_2 is None:
        model_name = getattr(settings, "PLAGIARISM_BGE_MODEL_2", None)
        if not model_name:
            raise VectorIndexError("PLAGIARISM_BGE_MODEL_2 未配置，无法加载辅助嵌入模型")
        try:
            from sentence_transformers import SentenceTransformer
            _model_2 = SentenceTransformer(
                model_name,
                device="cuda" if __import__("torch").cuda.is_available() else "cpu",
            )
        except Exception as e:
            raise VectorIndexError(f"加载辅助 BGE 模型失败: {e}", cause=e)
    return _model_2


class EmbeddingService:
    def __init__(self, batch_size: Optional[int] = None):
        self.batch_size = batch_size or settings.PLAGIARISM_EMBEDDING_BATCH_SIZE
        self.dim = settings.PLAGIARISM_MILVUS_DIM

    def encode(self, texts: List[str]) -> np.ndarray:
        if not texts:
            return np.array([], dtype=np.float32).reshape(0, self.dim)
        with layer_timer(logger, "embedding_encode", {"n": len(texts)}):
            model = _get_model()
            vecs = model.encode(
                texts,
                batch_size=self.batch_size,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
            return np.asarray(vecs, dtype=np.float32)


class EmbeddingService2:
    def __init__(self, batch_size: Optional[int] = None):
        self.batch_size = batch_size or settings.PLAGIARISM_EMBEDDING_BATCH_SIZE
        self.dim = getattr(settings, "PLAGIARISM_MILVUS_DIM_2", 512)

    def encode(self, texts: List[str]) -> np.ndarray:
        if not texts:
            return np.array([], dtype=np.float32).reshape(0, self.dim)
        with layer_timer(logger, "embedding_encode_2", {"n": len(texts)}):
            model = _get_model_2()
            vecs = model.encode(
                texts,
                batch_size=self.batch_size,
                show_progress_bar=False,
                normalize_embeddings=True,
            )
            return np.asarray(vecs, dtype=np.float32)


class DualEmbeddingService:
    def __init__(self, batch_size: Optional[int] = None):
        self.primary = EmbeddingService(batch_size)
        self.secondary = EmbeddingService2(batch_size)

    def encode_both(self, texts: List[str]) -> Tuple[np.ndarray, np.ndarray]:
        vec1 = self.primary.encode(texts)
        vec2 = self.secondary.encode(texts)
        return vec1, vec2

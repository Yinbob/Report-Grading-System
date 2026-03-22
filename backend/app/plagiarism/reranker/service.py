import hashlib
from collections import OrderedDict
from typing import List, Optional

from app.config import settings
from app.plagiarism.exceptions import RerankerError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer
from app.plagiarism.reranker.models import RerankResult
from app.plagiarism.preprocess.sentence_splitter import split_into_sentences

logger = get_plagiarism_logger("reranker")

_reranker = None
_pair_cache: Optional["OrderedDict[str, float]"] = None
_pair_cache_max: int = 0


def _pair_key(a: str, b: str, cand_idx: int) -> str:
    h = hashlib.sha256()
    h.update(a.encode("utf-8", errors="ignore"))
    h.update(b"\0")
    h.update(b.encode("utf-8", errors="ignore"))
    h.update(b"\0#")
    h.update(str(int(cand_idx)).encode("ascii"))
    h.update(b"\0")
    h.update(str(len(a)).encode("ascii"))
    h.update(b"\0")
    h.update(str(len(b)).encode("ascii"))
    return h.hexdigest()


def _get_pair_cache() -> Optional[OrderedDict[str, float]]:
    global _pair_cache, _pair_cache_max
    cap = int(getattr(settings, "PLAGIARISM_RERANKER_PAIR_CACHE_MAX", 8000) or 8000)
    if cap <= 0:
        return None
    if _pair_cache is None or cap != _pair_cache_max:
        _pair_cache = OrderedDict()
        _pair_cache_max = cap
    return _pair_cache


def _cache_put(cache: OrderedDict[str, float], key: str, val: float) -> None:
    cache[key] = val
    cache.move_to_end(key)
    while len(cache) > _pair_cache_max:
        cache.popitem(last=False)


def _get_reranker():
    global _reranker
    if _reranker is None:
        try:
            from sentence_transformers import CrossEncoder
            # 与 EmbeddingService 保持一致：优先使用 GPU，自动回退到 CPU
            try:
                import torch
                device = "cuda" if torch.cuda.is_available() else "cpu"
            except Exception:
                device = "cpu"

            _reranker = CrossEncoder(
                settings.PLAGIARISM_RERANKER_MODEL,
                max_length=512,
                device=device,
            )
        except Exception as e:
            raise RerankerError(f"加载 Reranker 模型失败: {e}", cause=e)
    return _reranker


class RerankerService:
    def __init__(
        self,
        high_threshold: Optional[float] = None,
        low_threshold: Optional[float] = None,
    ):
        self.high_threshold = high_threshold or settings.PLAGIARISM_RERANK_HIGH_THRESHOLD
        self.low_threshold = low_threshold or settings.PLAGIARISM_RERANK_LOW_THRESHOLD

    def _split_text(self, text: str, max_chars: int = 1500) -> List[str]:
        """
        将长文本按句子尽量不打断地切分为若干块，单块不超过 max_chars。
        """
        if not text:
            return []
        sentences = split_into_sentences(text)
        chunks: List[str] = []
        current = ""
        for sent in sentences:
            if len(current) + len(sent) <= max_chars:
                current += sent
            else:
                if current:
                    chunks.append(current)
                current = sent
        if current:
            chunks.append(current)
        return chunks or [text[:max_chars]]

    def rerank(
        self,
        query: str,
        candidates: List[str],
    ) -> List[RerankResult]:
        if not candidates:
            return []
        with layer_timer(logger, "rerank", {"n": len(candidates)}):
            model = _get_reranker()
            query_chunks = self._split_text(query, max_chars=1500) or [query[:1500]]
            max_chunks = getattr(settings, "PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS", 5) or 5
            query_chunks = query_chunks[:max_chunks]
            max_scores = [0.0 for _ in candidates]
            max_chunk_indices = [0 for _ in candidates]
            max_chunk_texts = ["" for _ in candidates]
            cand_clipped = [c[:2000] for c in candidates]
            n_c = len(candidates)
            cache = _get_pair_cache()
            flat_scores: List[Optional[float]] = []
            pair_keys_flat: List[str] = []
            for chunk in query_chunks:
                for i in range(n_c):
                    pk = _pair_key(chunk, cand_clipped[i], i)
                    pair_keys_flat.append(pk)
                    if cache is not None and pk in cache:
                        cache.move_to_end(pk)
                        flat_scores.append(cache[pk])
                    else:
                        flat_scores.append(None)
            miss_pairs: List[List[str]] = []
            miss_flat_idx: List[int] = []
            for fi, sc in enumerate(flat_scores):
                if sc is None:
                    chunk_idx = fi // n_c if n_c else 0
                    ci = fi % n_c if n_c else 0
                    miss_flat_idx.append(fi)
                    miss_pairs.append([query_chunks[chunk_idx], cand_clipped[ci]])
            if miss_pairs:
                predicted = model.predict(miss_pairs, convert_to_numpy=True)
                if hasattr(predicted, "tolist"):
                    predicted = predicted.tolist()
                elif hasattr(predicted, "__iter__") and not isinstance(predicted, list):
                    predicted = list(predicted)
                if isinstance(predicted, float):
                    predicted = [predicted]
                for j, fi in enumerate(miss_flat_idx):
                    sc = predicted[j]
                    s = float(sc) if hasattr(sc, "__float__") else sc
                    if s < 0 or s > 1:
                        s = max(0.0, min(1.0, (s + 1) / 2.0))
                    flat_scores[fi] = s
                    if cache is not None:
                        _cache_put(cache, pair_keys_flat[fi], s)
            for k, sc in enumerate(flat_scores):
                if sc is None:
                    raise RerankerError("rerank: 部分 query-段落对未得到分数")
                s = float(sc)
                chunk_idx = k // n_c if n_c else 0
                i = k % n_c if n_c else 0
                if s > max_scores[i]:
                    max_scores[i] = s
                    max_chunk_indices[i] = chunk_idx
                    max_chunk_texts[i] = query_chunks[chunk_idx]
            results = [
                RerankResult(
                    text=text,
                    score=max_scores[i],
                    index=i,
                    query_chunk_index=max_chunk_indices[i],
                    query_chunk_text=max_chunk_texts[i],
                )
                for i, text in enumerate(candidates)
            ]
            results.sort(key=lambda x: x.score, reverse=True)
            return results

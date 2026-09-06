from typing import List, Optional, Dict, Any, Set, Tuple

import json
import os
import threading
import time
from pathlib import Path

import faiss
import numpy as np

from app.config import settings
from app.plagiarism.exceptions import VectorIndexError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer
from app.plagiarism.vector_index.models import SearchResult

logger = get_plagiarism_logger("vector_index")
_lock = threading.RLock()

TEXT_MAX_LEN = 2000

_valid_paper_ids_cache: Optional[Tuple[float, Set[str]]] = None
_VALID_PAPER_IDS_TTL_SEC = 60.0


def _invalidate_valid_paper_ids_cache() -> None:
    global _valid_paper_ids_cache
    with _lock:
        _valid_paper_ids_cache = None


def _index_dir() -> Path:
    base = Path(settings.UPLOAD_DIR)
    return base / "plagiarism_index"


def _index_path() -> Path:
    return _index_dir() / "faiss.index"


def _id_map_path() -> Path:
    return _index_dir() / "id_map.json"


# ---- 辅助模型索引路径 ----
def _index_dir_2() -> Path:
    base = Path(settings.UPLOAD_DIR)
    return base / "plagiarism_index_2"


def _index_path_2() -> Path:
    return _index_dir_2() / "faiss.index"


def _id_map_path_2() -> Path:
    return _index_dir_2() / "id_map.json"


def _load_index(dim: int, idx_path: Optional[Path] = None) -> faiss.IndexFlatIP:
    if idx_path is None:
        idx_path = _index_path()
    index_dir = idx_path.parent
    index_dir.mkdir(parents=True, exist_ok=True)
    if idx_path.exists():
        try:
            index = faiss.read_index(str(idx_path))
            return index  # type: ignore[return-value]
        except Exception as e:
            logger.warning("加载 Faiss 索引失败，将重新构建: %s", e)
    return faiss.IndexFlatIP(dim)


def _load_id_map(id_map_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    if id_map_path is None:
        id_map_path = _id_map_path()
    if not id_map_path.exists():
        return {}
    try:
        with id_map_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): v for k, v in data.items()}
    except Exception as e:
        logger.warning("加载 id_map.json 失败，将重新初始化: %s", e)
        return {}


def _save_index_and_map(
    index: faiss.IndexFlatIP,
    id_map: Dict[str, Dict[str, Any]],
    idx_path: Optional[Path] = None,
    id_map_path: Optional[Path] = None,
) -> None:
    if idx_path is None:
        idx_path = _index_path()
    if id_map_path is None:
        id_map_path = _id_map_path()
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    faiss.write_index(index, str(idx_path))
    with id_map_path.open("w", encoding="utf-8") as f:
        json.dump(id_map, f, ensure_ascii=False)


class VectorIndex:
    """
    使用本地 Faiss IndexFlatIP 存储句向量，并通过 id_map.json 维护
    Faiss 内部 id 与 (paper_id, para_index, text, para_type) 的映射。
    """

    def __init__(
        self,
        top_k: Optional[int] = None,
        dim: Optional[int] = None,
        index_dir: Optional[Path] = None,
    ):
        self.top_k = top_k or settings.PLAGIARISM_VECTOR_TOP_K
        self.dim = dim or settings.PLAGIARISM_MILVUS_DIM
        self._custom_index_dir = index_dir

    def _get_index_dir(self) -> Path:
        if self._custom_index_dir:
            return self._custom_index_dir
        return _index_dir()

    def _get_index_path(self) -> Path:
        return self._get_index_dir() / "faiss.index"

    def _get_id_map_path(self) -> Path:
        return self._get_index_dir() / "id_map.json"

    def insert(
        self,
        paper_id: str,
        texts: List[str],
        para_types: Optional[List[str]] = None,
        emb_service: Any = None,
    ) -> None:
        if not texts:
            return
        idx_path = self._get_index_path()
        id_map_path = self._get_id_map_path()

        with _lock:
            with layer_timer(logger, "vector_insert", {"paper_id": paper_id, "n": len(texts)}):
                try:
                    index = _load_index(self.dim, idx_path)
                    id_map = _load_id_map(id_map_path)

                    if emb_service is None:
                        from app.plagiarism.embedding import EmbeddingService
                        emb = EmbeddingService()
                    else:
                        emb = emb_service
                    vectors = emb.encode(texts)
                    if vectors.shape[1] != self.dim:
                        raise VectorIndexError(
                            f"向量维度不匹配: 期望 {self.dim}, 实际 {vectors.shape[1]}"
                        )

                    start_id = index.ntotal
                    n = vectors.shape[0]
                    ids = np.arange(start_id, start_id + n, dtype=np.int64)

                    index.add(vectors)

                    types = para_types or ["body"] * len(texts)
                    for offset, (text, t) in enumerate(zip(texts, types)):
                        internal_id = int(ids[offset])
                        id_map[str(internal_id)] = {
                            "paper_id": paper_id,
                            "para_index": offset,
                            "text": text[: TEXT_MAX_LEN - 1],
                            "para_type": t,
                        }

                    _save_index_and_map(index, id_map, idx_path, id_map_path)
                    _invalidate_valid_paper_ids_cache()
                except Exception as e:
                    raise VectorIndexError(f"写入向量索引失败: {e}", cause=e)

    def get_valid_paper_ids(self) -> Set[str]:
        global _valid_paper_ids_cache
        now = time.monotonic()
        with _lock:
            if _valid_paper_ids_cache is not None:
                ts, ids = _valid_paper_ids_cache
                if now - ts < _VALID_PAPER_IDS_TTL_SEC:
                    return ids
        from app.database import SessionLocal
        from app.models.history_document import HistoryDocument
        db = SessionLocal()
        try:
            rows = db.query(HistoryDocument.id).all()
            ids = {str(r[0]) for r in rows}
        finally:
            db.close()
        with _lock:
            _valid_paper_ids_cache = (time.monotonic(), ids)
        return ids

    def search(
        self,
        query_vec: np.ndarray,
        top_k: Optional[int] = None,
        filter_ids: Optional[Set[str]] = None,
    ) -> List[SearchResult]:
        top_k = top_k or self.top_k
        if filter_ids:
            search_k = top_k * 5
        else:
            search_k = top_k * 8
        if query_vec.ndim == 1:
            query_vec = query_vec.reshape(1, -1)
        idx_path = self._get_index_path()
        id_map_path = self._get_id_map_path()
        with _lock:
            with layer_timer(logger, "vector_search", {"top_k": search_k}):
                try:
                    index = _load_index(self.dim, idx_path)
                    id_map = _load_id_map(id_map_path)
                    if index.ntotal == 0:
                        return []
                    if query_vec.shape[1] != self.dim:
                        raise VectorIndexError(
                            f"查询向量维度不匹配: 期望 {self.dim}, 实际 {query_vec.shape[1]}"
                        )
                    search_k = min(search_k, index.ntotal)
                    scores, idx = index.search(query_vec.astype(np.float32), search_k)
                    out: List[SearchResult] = []
                    valid_ids = self.get_valid_paper_ids() if filter_ids is None else None
                    for i in range(idx.shape[1]):
                        internal_id = int(idx[0, i])
                        meta = id_map.get(str(internal_id))
                        if not meta:
                            continue
                        pid = str(meta.get("paper_id") or "")
                        if filter_ids is not None and pid not in filter_ids:
                            continue
                        if filter_ids is None and valid_ids is not None and pid not in valid_ids:
                            continue
                        out.append(
                            SearchResult(
                                paper_id=pid,
                                para_index=int(meta.get("para_index") or 0),
                                text=str(meta.get("text") or ""),
                                score=float(scores[0, i]),
                                para_type=meta.get("para_type"),
                            )
                        )
                        if len(out) >= top_k:
                            break
                    return out
                except Exception as e:
                    raise VectorIndexError(f"向量检索失败: {e}", cause=e)

    def search_multi_texts(
        self,
        query_texts: List[str],
        top_k: Optional[int] = None,
        filter_ids: Optional[Set[str]] = None,
        emb_service: Any = None,
    ) -> List[SearchResult]:
        if not query_texts:
            return []
        if emb_service is None:
            from app.plagiarism.embedding import EmbeddingService
            emb = EmbeddingService()
        else:
            emb = emb_service
        norm_query_texts = [qt[:8000] for qt in query_texts]
        try:
            query_vecs = emb.encode(norm_query_texts)
        except Exception:
            query_vecs = []
        all_results: list[SearchResult] = []
        for idx, _qt in enumerate(query_texts):
            try:
                if len(query_vecs) == 0:
                    vec = emb.encode([_qt[:8000]])[0]
                else:
                    vec = query_vecs[idx]
                results = self.search(vec, top_k=top_k, filter_ids=filter_ids)
                all_results.extend(results)
            except Exception:
                continue
        if not all_results:
            return []
        # 合并去重，按 (paper_id, para_index) 取最高分
        unique: dict[tuple[str, int], SearchResult] = {}
        for r in all_results:
            key = (r.paper_id, r.para_index)
            if key not in unique or r.score > unique[key].score:
                unique[key] = r
        merged = list(unique.values())
        merged.sort(key=lambda x: x.score, reverse=True)
        final_top_k = top_k or self.top_k
        return merged[:final_top_k]

    def delete_by_paper_id(self, paper_id: str) -> None:
        idx_path = self._get_index_path()
        id_map_path = self._get_id_map_path()
        with _lock:
            with layer_timer(logger, "vector_delete_by_paper", {"paper_id": paper_id}):
                if not idx_path.exists():
                    return

                try:
                    index = _load_index(self.dim, idx_path)
                    id_map = _load_id_map(id_map_path)
                    if not id_map or index.ntotal == 0:
                        return

                    kept_items: List[Dict[str, Any]] = []
                    for internal_id_str, meta in id_map.items():
                        if str(meta.get("paper_id")) == str(paper_id):
                            continue
                        kept_items.append(
                            {
                                "paper_id": str(meta.get("paper_id") or ""),
                                "para_index": int(meta.get("para_index") or 0),
                                "text": str(meta.get("text") or ""),
                                "para_type": meta.get("para_type") or "body",
                            }
                        )

                    if not kept_items:
                        try:
                            os.remove(str(idx_path))
                        except OSError:
                            pass
                        try:
                            os.remove(str(id_map_path))
                        except OSError:
                            pass
                        _invalidate_valid_paper_ids_cache()
                        return

                    new_index = faiss.IndexFlatIP(self.dim)
                    from app.plagiarism.embedding import EmbeddingService

                    emb = EmbeddingService()
                    texts = [item["text"] for item in kept_items]
                    vectors = emb.encode(texts)

                    if vectors.shape[1] != self.dim:
                        raise VectorIndexError(
                            f"重建时向量维度不匹配: 期望 {self.dim}, 实际 {vectors.shape[1]}"
                        )

                    new_index.add(vectors)
                    new_id_map: Dict[str, Dict[str, Any]] = {}
                    for internal_id, meta in enumerate(kept_items):
                        new_id_map[str(internal_id)] = meta

                    _save_index_and_map(new_index, new_id_map, idx_path, id_map_path)
                    _invalidate_valid_paper_ids_cache()
                except Exception as e:
                    raise VectorIndexError(f"删除向量索引失败: {e}", cause=e)


class DualVectorIndex:
    def __init__(
        self,
        top_k: Optional[int] = None,
    ):
        self.top_k = top_k or settings.PLAGIARISM_VECTOR_TOP_K
        self.primary = VectorIndex(top_k=top_k, dim=settings.PLAGIARISM_MILVUS_DIM)
        dim_2 = getattr(settings, "PLAGIARISM_MILVUS_DIM_2", None)
        if dim_2:
            self.secondary = VectorIndex(
                top_k=top_k,
                dim=dim_2,
                index_dir=_index_dir_2(),
            )
        else:
            self.secondary = None

    def search_both(
        self,
        query_chunks: List[str],
        top_k: Optional[int] = None,
        filter_ids: Optional[Set[str]] = None,
    ) -> Tuple[List[SearchResult], List[SearchResult]]:
        from app.plagiarism.embedding import EmbeddingService, EmbeddingService2
        results_1 = self.primary.search_multi_texts(
            query_chunks, top_k, filter_ids, emb_service=EmbeddingService()
        )
        results_2 = []
        if self.secondary:
            results_2 = self.secondary.search_multi_texts(
                query_chunks, top_k, filter_ids, emb_service=EmbeddingService2()
            )
        return results_1, results_2

    def insert_both(
        self,
        paper_id: str,
        texts: List[str],
        para_types: Optional[List[str]] = None,
    ) -> None:
        from app.plagiarism.embedding import EmbeddingService, EmbeddingService2
        self.primary.insert(paper_id, texts, para_types, emb_service=EmbeddingService())
        if self.secondary:
            self.secondary.insert(paper_id, texts, para_types, emb_service=EmbeddingService2())

    def delete_both(self, paper_id: str) -> None:
        self.primary.delete_by_paper_id(paper_id)
        if self.secondary:
            self.secondary.delete_by_paper_id(paper_id)

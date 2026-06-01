"""
批量互查：将本批各篇切块向量合并为内存中的临时结构（不落盘）。
对某篇作 query 时排除该篇自身切块，一次性与「其余所有篇」的切块算相似度并分组，
得到与现有 pairwise 块召回一致的 {text, score} 列表，供重排层使用。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Tuple

import numpy as np

from app.config import settings
from app.plagiarism.plagiarism_log import get_plagiarism_logger
from app.plagiarism.vector_index.temp_pairwise_faiss import max_inner_product_per_doc_chunk

logger = get_plagiarism_logger("batch_mutual_vector_pool")


class BatchMutualVectorPool:
    """互查结束后丢弃本实例即可释放（无全局状态）。"""

    def __init__(self, embed_cache: Dict[str, Tuple[List[str], Any]], max_chunks_per_doc: int):
        self.cache = embed_cache
        max_row = max(1, int(max_chunks_per_doc))
        rows: List[np.ndarray] = []
        self.owners: List[str] = []
        self.texts: List[str] = []
        for fn in sorted(embed_cache.keys()):
            ch, ve = embed_cache[fn]
            take_n = min(len(ch), max_row)
            for i in range(take_n):
                rows.append(np.asarray(ve[i], dtype=np.float32))
                self.owners.append(fn)
                self.texts.append(ch[i])
        if not rows:
            self.all_vecs = np.zeros((0, int(getattr(settings, "PLAGIARISM_MILVUS_DIM", 1024) or 1024)), dtype=np.float32)
        else:
            self.all_vecs = np.stack(rows, axis=0)

    def precompute_forward_by_query(self, top_k_cap: int) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """
        对每个 query 篇 fn：在「除 fn 外所有篇」的切块上算 max_q(sim)，按目标篇分组，
        每目标篇取分数最高的 top_k_cap 个块（与 _pairwise_from_cached_chunks_vecs 语义一致）。
        """
        out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {fn: {} for fn in self.cache}
        if self.all_vecs.shape[0] == 0:
            return out
        tk = max(1, int(top_k_cap))
        for query_fn in self.cache:
            _qc, qv = self.cache[query_fn]
            if qv is None or getattr(qv, "size", 0) == 0:
                continue
            qv = np.asarray(qv, dtype=np.float32)
            mask = np.array([o != query_fn for o in self.owners], dtype=bool)
            idxs = np.where(mask)[0]
            if len(idxs) == 0:
                continue
            V_other = self.all_vecs[idxs]
            max_per_col = max_inner_product_per_doc_chunk(qv, V_other)
            buck: Dict[str, List[Tuple[float, str]]] = defaultdict(list)
            for j in range(len(idxs)):
                row_i = int(idxs[j])
                own = self.owners[row_i]
                buck[own].append((float(max_per_col[j]), self.texts[row_i]))
            for tgt, items in buck.items():
                items.sort(key=lambda x: -x[0])
                out[query_fn][tgt] = [
                    {"text": t, "score": s} for s, t in items[:tk]
                ]
        try:
            logger.info(
                "batch mutual vector pool: stacked_rows=%d files=%d",
                self.all_vecs.shape[0],
                len(self.cache),
            )
        except Exception:
            pass
        return out

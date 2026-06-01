"""
批量互查 / pairwise：在内存中构建临时的 faiss.IndexFlatIP（不落盘、无 id_map），
对文档侧切块向量做与单文件库检索相同的 flat 内积 search；多 query 块时对同一文档块取 max。
BGE 仍负责 encode，本模块仅替换 top-k 前的「query×doc 内积聚合」实现。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from app.config import settings
from app.plagiarism.plagiarism_log import get_plagiarism_logger

logger = get_plagiarism_logger("temp_pairwise_faiss")


def max_inner_product_per_doc_chunk(
    qv: Any,
    dv: Any,
) -> np.ndarray:
    """
    对每个文档块 j，返回 max_i inner_product(qv[i], dv[j])，长度 nd，与 np.max(qv @ dv.T, axis=0) 一致。
    qv: (nq, dim), dv: (nd, dim)，float32；向量应已与 EmbeddingService 一致（已 L2 归一化）。
    """
    qv = np.asarray(qv, dtype=np.float32)
    dv = np.asarray(dv, dtype=np.float32)
    nd = int(dv.shape[0])
    nq = int(qv.shape[0])
    if nd == 0 or nq == 0:
        return np.zeros((0,), dtype=np.float32)

    if not bool(getattr(settings, "PLAGIARISM_PAIRWISE_USE_TEMP_FAISS", True)):
        sims = qv @ dv.T
        return np.max(sims, axis=0)

    try:
        import faiss

        dim = int(qv.shape[1])
        if int(dv.shape[1]) != dim:
            raise ValueError("qv/dv dim mismatch")
        index = faiss.IndexFlatIP(dim)
        index.add(dv)
        k = nd
        best = np.full(nd, -1e9, dtype=np.float32)
        for i in range(nq):
            D, I = index.search(qv[i : i + 1], k)
            for j in range(int(I.shape[1])):
                col = int(I[0, j])
                if col < 0:
                    continue
                sc = float(D[0, j])
                if sc > best[col]:
                    best[col] = sc
        return best
    except Exception as e:
        try:
            logger.warning("temp pairwise Faiss failed, fallback numpy: %s", str(e))
        except Exception:
            pass
        sims = qv @ dv.T
        return np.max(sims, axis=0)

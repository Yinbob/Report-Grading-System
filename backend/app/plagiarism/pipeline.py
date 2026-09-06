import difflib
import re
import time
from typing import List, Dict, Any, Optional, Tuple, Set
from app.config import settings
from app.plagiarism.plagiarism_log import get_plagiarism_logger
from app.plagiarism.exceptions import (
    PlagiarismPreprocessError,
    FingerprintIndexError,
    VectorIndexError,
    RerankerError,
    LLMJudgeError,
)
from app.core.llm_integration.client import LLMClient

logger = get_plagiarism_logger("pipeline")


def _gate_similar_segments(
    segments: Optional[List[Dict[str, Any]]],
    similarity_service: Any,
) -> List[Dict[str, Any]]:
    """
    输出前按字面相似度与最短长度过滤，避免「展示分个位数」与 text1/text2 明显不对齐仍被展示。
    """
    if not segments:
        return []
    min_lex = float(
        getattr(settings, "PLAGIARISM_EVIDENCE_MIN_FRAGMENT_LEX_DISPLAY", 0.18) or 0.18
    )
    min_chars = int(
        getattr(settings, "PLAGIARISM_EVIDENCE_MIN_FRAGMENT_SEGMENT_CHARS", 40) or 40
    )
    out: List[Dict[str, Any]] = []
    for s in segments:
        if float(s.get("similarity", 0) or 0) >= 99.0:
            out.append(dict(s))
            continue
        t1 = (s.get("text1_segment") or "").strip()
        t2 = (s.get("text2_segment") or "").strip()
        if len(t1) < min_chars or len(t2) < min_chars:
            continue
        lp = float(similarity_service.calculate_similarity(t1, t2))
        ratio = difflib.SequenceMatcher(
            None, t1[: min(6000, len(t1))], t2[: min(6000, len(t2))]
        ).ratio()
        q = max(lp, ratio)
        if q < min_lex:
            continue
        row = dict(s)
        row["similarity"] = round(q * 100.0, 2)
        out.append(row)
    return out


def _split_text(text: str, max_chars: int = 1500) -> List[str]:
    """
    与重排器一致的按句分块，用于向量多块检索。
    """
    try:
        from app.plagiarism.preprocess.sentence_splitter import split_into_sentences
        sentences = split_into_sentences(text or "")
    except Exception:
        sentences = [(text or "")]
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
    return chunks or [(text or "")[:max_chars]]


def _pairwise_doc_chunks_with_ip_scores(
    emb: Any,
    query_text: str,
    doc_text: str,
    vector_chunk_max_chars: int,
    top_k_cap: int,
) -> List[Dict[str, Any]]:
    enc_cap = 8000
    q_chunks = _split_text(query_text or "", max_chars=vector_chunk_max_chars)
    if not q_chunks:
        q_chunks = [(query_text or "")[:vector_chunk_max_chars]]
    d_chunks = _split_text(doc_text or "", max_chars=vector_chunk_max_chars)
    if not d_chunks:
        if (doc_text or "").strip():
            d_chunks = [(doc_text or "")[:10000]]
        else:
            return []
    max_score = max(1, int(getattr(settings, "PLAGIARISM_PAIRWISE_MAX_DOC_CHUNKS_TO_SCORE", 120) or 120))
    try:
        from app.plagiarism.vector_index.temp_pairwise_faiss import max_inner_product_per_doc_chunk

        qv = emb.encode([c[:enc_cap] for c in q_chunks])
        take = d_chunks[:max_score] if len(d_chunks) > max_score else d_chunks
        dv = emb.encode([c[:enc_cap] for c in take])
        if qv.size == 0 or dv.size == 0:
            raise ValueError("empty embedding")
        max_per_d = max_inner_product_per_doc_chunk(qv, dv)
        scored = [{"text": take[i], "score": float(max_per_d[i])} for i in range(len(take))]
        scored.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
        return scored[:top_k_cap]
    except Exception as e:
        try:
            logger.warning("pairwise in-memory embedding rank failed: %s", str(e))
        except Exception:
            pass
        fb = d_chunks[:top_k_cap] if d_chunks else []
        return [{"text": ch, "score": 0.45} for ch in fb]


def _pairwise_from_cached_chunks_vecs(
    q_chunks: List[str],
    qv: Any,
    d_chunks: List[str],
    dv: Any,
    top_k_cap: int,
    max_score: int,
) -> List[Dict[str, Any]]:
    import numpy as np

    if not q_chunks or not d_chunks or qv.size == 0 or dv.size == 0:
        return []
    take_n = min(len(d_chunks), max(1, max_score))
    take = d_chunks[:take_n]
    dv_use = np.asarray(dv[:take_n], dtype=np.float32)
    if dv_use.shape[0] != len(take):
        return []
    try:
        from app.plagiarism.vector_index.temp_pairwise_faiss import max_inner_product_per_doc_chunk

        max_per_d = max_inner_product_per_doc_chunk(qv, dv_use)
        scored = [{"text": take[i], "score": float(max_per_d[i])} for i in range(len(take))]
        scored.sort(key=lambda x: float(x.get("score") or 0.0), reverse=True)
        return scored[:top_k_cap]
    except Exception as e:
        try:
            logger.warning("pairwise cached ip failed: %s", str(e))
        except Exception:
            pass
        fb = d_chunks[:top_k_cap] if d_chunks else []
        return [{"text": ch, "score": 0.45} for ch in fb]


def _merge_with_relaxed_full_doc_segments(
    similarity_service: Any,
    query_text: str,
    full_doc_text: str,
    existing: List[Dict[str, Any]],
    max_segments: int,
) -> List[Dict[str, Any]]:
    dedup_n = getattr(settings, "PLAGIARISM_EVIDENCE_DEDUP_PREFIX_CHARS", 80)
    seen: Set[str] = set()
    out: List[Dict[str, Any]] = []

    def _add_from_list(items: List[Dict[str, Any]]) -> None:
        for s in items or []:
            if len(out) >= max_segments:
                return
            t1 = s.get("text1_segment", "") or ""
            t2 = s.get("text2_segment", "") or ""
            key = (t1[:dedup_n] + "||" + t2[:dedup_n])
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "text1_segment": t1,
                    "text2_segment": t2,
                    "similarity": s.get("similarity", 0),
                    "position1": s.get("position1"),
                    "position2": s.get("position2"),
                }
            )

    _add_from_list(existing)
    extra = similarity_service.find_similar_segments(
        query_text,
        full_doc_text or "",
        min_length=getattr(settings, "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_MIN_LENGTH_RELAX", 10),
        threshold=getattr(settings, "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_THRESHOLD_RELAX", 0.08),
        overall_min_sim=getattr(settings, "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_OVERALL_MIN_SIM_RELAX", 0.0),
    ) or []
    _add_from_list(
        [
            {
                "text1_segment": s.get("text1_segment", ""),
                "text2_segment": s.get("text2_segment", ""),
                "similarity": s.get("similarity", 0),
                "position1": s.get("position1"),
                "position2": s.get("position2"),
            }
            for s in extra
        ]
    )
    out.sort(key=lambda x: float(x.get("similarity", 0) or 0), reverse=True)
    return out[:max_segments]


def _looks_like_bibliography_chunk(text: str) -> bool:
    """
    向量块常为参考文献行；与正文段落在 CrossEncoder 上易因「学术英语/格式」误高分。
    用于过滤对比侧候选，避免展示 [n]Author,...Proc... 类条目作为「相似正文」。
    """
    t = (text or "").strip()
    if not t:
        return True
    first_line = t.split("\n", 1)[0].strip()
    # [1] … / [12] … 国标或普通编号参考文献行
    if re.match(r"^\[\d{1,3}\]", first_line):
        return True
    # 英文会议/期刊固定片段
    if "//Proc" in t or "[C]//" in t or re.search(r"\b(?:doi\.org|DOI:)\s*\S", t, re.I):
        return True
    # 期刊预印本一行
    if re.search(r"prepublish\s*\(\s*20\d{2}\s*\)", t, re.I):
        return True
    if first_line.startswith('"') and "prepublish" in t and len(t) < 500:
        return True
    # 纯英文短条目 + 年份页码，无正文叙述结构
    if len(t) < 500 and not re.search(r"[\u4e00-\u9fff]", t):
        if re.search(r"\d{4}\s*:\s*\d+\s*-\s*\d+", t) and t.count(",") >= 3:
            return True
    # 期刊/文献类型标记结尾：如 "... semantic segmentation [J]."
    st = t.rstrip()
    if re.search(r"\[[A-Z]{1,2}\]\s*\.\s*$", st):
        return True
    if len(t) < 400 and not re.search(r"[\u4e00-\u9fff]", t):
        if re.search(r"\b(?:survey|review|proceedings)\b", t, re.I) and "[" in t and "]" in t:
            return True
    return False


def _best_window_against_candidate(
    text: str,
    cand: str,
    similarity_service: Any,
    max_out: int,
) -> str:
    """
    在一段很长的原文内滑动窗口，取与对比段 cand 字面相似度最高的一小段用于展示。
    解决分句失败时整段被当成「一句」、或 find_similar_segments 仍给出过长 text1 的问题。
    """
    t = (text or "").strip()
    if not t or max_out < 80:
        return (text or "")[:max_out] if max_out else t
    if len(t) <= max_out:
        return t
    cand_head = (cand or "")[:2000]
    win = int(getattr(settings, "PLAGIARISM_EVIDENCE_QUERY_SNIPPET_WINDOW_CHARS", 300) or 300)
    win = max(120, min(win, max_out))
    step = max(40, win // 5)
    best_sc = -1.0
    best_sub = t[:max_out]
    i = 0
    while i < len(t):
        w = t[i : i + win]
        if len(w) < 30:
            break
        sc = float(similarity_service.calculate_similarity(w, cand_head))
        if sc > best_sc:
            best_sc = sc
            best_sub = w
        i += step
    if len(best_sub) > max_out:
        best_sub = best_sub[:max_out]
    return best_sub


def _clip_evidence_text1_against_candidate(
    text1: str,
    cand: str,
    similarity_service: Any,
) -> str:
    max_snip = int(getattr(settings, "PLAGIARISM_EVIDENCE_QUERY_SNIPPET_MAX_CHARS", 650) or 650)
    if len(text1) <= max_snip:
        return text1
    return _best_window_against_candidate(text1, cand, similarity_service, max_snip)


def _evidence_segments_from_rerank(
    reranked: List[Any],
    query_text: str,
    max_segments: int,
    similarity_service: Any,
) -> List[Dict[str, Any]]:
    """
    全文 text_sim 很低但 reranker 对某向量块打高分时，find_similar_segments 的窗口采样可能对不齐命中区域，
    导致 evidence 为空。此处用 reranker 已对齐的 query_chunk_text + 候选段落做可解释展示。

    多个向量候选可能共用同一段 query_chunk_text（同一查询子块与多篇库中段落分别高分），
    合并为「一条原文 + 多条对比（拼接）」，避免界面重复展示相同原文。

    展示相似度以 rerank 分为准；同时过滤参考文献块并要求最低字面重叠，减少「正文对参考文献」误展示。
    """
    preview = int(getattr(settings, "PLAGIARISM_EVIDENCE_PREVIEW_CHARS", 300) or 300)
    t1_preview = max(preview * 2, 200)
    t2_each = max(preview * 3, 400)
    min_score = float(getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_SCORE", 0.55) or 0.55)
    min_chars = int(getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_CHARS", 50) or 50)
    min_lex = float(getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_DIRECT_MIN_LEXICAL_SIM", 0.06) or 0.06)
    cand_lex_len = int(getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_LEXICAL_CAND_CHARS", 2000) or 2000)
    lex_cap = 6000
    filter_bib = bool(getattr(settings, "PLAGIARISM_EVIDENCE_FILTER_BIBLIOGRAPHY_CHUNKS", True))

    def _collect_one_pass(apply_bib_filter: bool) -> List[Dict[str, Any]]:
        acc: List[Dict[str, Any]] = []
        seen_local: Set[Tuple[str, str]] = set()
        for r in (reranked or []):
            if len(acc) >= max_segments:
                break
            if not r or getattr(r, "text", None) is None:
                continue
            sc = float(getattr(r, "score", 0.0) or 0.0)
            if sc < min_score:
                continue
            qchunk = (getattr(r, "query_chunk_text", None) or "").strip()
            if not qchunk:
                qchunk = (query_text or "")[:t1_preview]
            cand = (r.text or "").strip()
            if len(cand) < min_chars:
                continue
            if apply_bib_filter and filter_bib and _looks_like_bibliography_chunk(cand):
                continue
            lex = float(
                similarity_service.calculate_similarity(
                    qchunk[:lex_cap],
                    cand[:cand_lex_len],
                )
            )
            bypass = getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_LEXICAL_BYPASS_SCORE", None)
            if bypass is None:
                bypass = 0.88
            if sc < float(bypass) and lex < min_lex:
                continue
            t1 = (qchunk or "")[:t1_preview]
            t2 = cand[:t2_each]
            if not t1 or not t2:
                continue
            lex_pair = float(similarity_service.calculate_similarity(t1, t2))
            min_lp = float(
                getattr(settings, "PLAGIARISM_EVIDENCE_DIRECT_MIN_LEXPAIR", 0.10) or 0.10
            )
            if lex_pair < min_lp:
                continue
            cap_extra = float(
                getattr(
                    settings,
                    "PLAGIARISM_EVIDENCE_DISPLAY_SEMANTIC_LEXICAL_GAP_CAP",
                    0.14,
                )
                or 0.14
            )
            display_01 = min(float(sc), float(lex_pair) + cap_extra)
            key = (" ".join(t1.split())[:120], " ".join(t2.split())[:120])
            if key in seen_local:
                continue
            seen_local.add(key)
            acc.append(
                {
                    "text1_segment": t1,
                    "text2_segment": t2,
                    "similarity": round(display_01 * 100.0, 2),
                    "position1": None,
                    "position2": None,
                }
            )
        return acc

    out = _collect_one_pass(apply_bib_filter=True)
    if not out and filter_bib and (reranked or []):
        out = _collect_one_pass(apply_bib_filter=False)
    return out


def _run_similarity_fallback(
    query_text: str,
    comparison_docs: List[Dict[str, Any]],
    similarity_service: Any,
) -> List[Dict[str, Any]]:
    results = []
    overall_min_sim = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
    for doc in comparison_docs:
        text = doc.get("text") or ""
        if getattr(similarity_service, "texts_near_duplicate", None) and similarity_service.texts_near_duplicate(
            query_text, text
        ):
            pc = int(
                getattr(settings, "PLAGIARISM_SELF_CHECK_PREVIEW_CHARS", 1200) or 1200
            )
            results.append(
                {
                    "doc_id": doc.get("doc_id"),
                    "filename": doc.get("filename", ""),
                    "similarity": 100.0,
                    "similar_segments": [
                        {
                            "text1_segment": (query_text or "")[:pc],
                            "text2_segment": text[:pc],
                            "similarity": 100.0,
                        }
                    ],
                    "lexical_similarity": 100.0,
                    "reranker_max_similarity": 100.0,
                }
            )
            continue
        sim = similarity_service.calculate_similarity(query_text, text)
        segments = []
        if sim >= overall_min_sim:
            segments = similarity_service.find_similar_segments(query_text, text)
        rs = round(sim * 100, 2)
        results.append({
            "doc_id": doc.get("doc_id"),
            "filename": doc.get("filename", ""),
            "similarity": rs,
            "similar_segments": [
                {
                    "text1_segment": s.get("text1_segment", ""),
                    "text2_segment": s.get("text2_segment", ""),
                    "similarity": s.get("similarity", 0),
                    "position1": s.get("position1"),
                    "position2": s.get("position2"),
                }
                for s in (segments or [])
            ],
            "lexical_similarity": rs,
            "reranker_max_similarity": 0.0,
        })
    for r in results:
        r["similar_segments"] = _gate_similar_segments(
            r.get("similar_segments"), similarity_service
        )
    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results


def _run_batch_pipeline(
    query_text: str,
    comparison_docs: List[Dict[str, Any]],
    similarity_service: Any,
    llm_client: Optional[LLMClient] = None,
    use_reranker: Optional[bool] = None,
    use_llm_judge: Optional[bool] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, bool]]:
    results = []
    overall_min_sim = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
    eff_use_reranker = settings.PLAGIARISM_USE_RERANKER if use_reranker is None else bool(use_reranker)
    eff_use_llm = settings.PLAGIARISM_USE_LLM_JUDGE if use_llm_judge is None else bool(use_llm_judge)
    used_layers: Dict[str, bool] = {
        "fingerprint": False,
        "vector": False,
        "reranker": False,
        "llm_judge": False,
        "fallback_similarity": False,
    }
    try:
        logger.info(
            "pipeline toggles(batch): reranker=%s, llm_judge=%s",
            eff_use_reranker,
            eff_use_llm,
        )
    except Exception:
        pass
    if not eff_use_reranker:
        used_layers["fallback_similarity"] = True
        return _run_similarity_fallback(query_text, comparison_docs, similarity_service), used_layers
    try:
        from app.plagiarism.reranker import RerankerService
        reranker = RerankerService()
        used_layers["reranker"] = True
        alpha = getattr(settings, "PLAGIARISM_RERANKER_ALPHA", 0.6) or 0.6
        disagree_threshold = getattr(settings, "PLAGIARISM_LLM_DISAGREE_THRESHOLD", 0.2) or 0.2
        chunk_chars = getattr(settings, "PLAGIARISM_BATCH_RERANK_CHUNK_CHARS", 1000) or 1000
        max_chunks = getattr(settings, "PLAGIARISM_BATCH_RERANK_MAX_CHUNKS", 15) or 15
        for doc in comparison_docs:
            text = doc.get("text") or ""
            if getattr(similarity_service, "texts_near_duplicate", None) and similarity_service.texts_near_duplicate(
                query_text, text
            ):
                pc = int(
                    getattr(settings, "PLAGIARISM_SELF_CHECK_PREVIEW_CHARS", 1200) or 1200
                )
                results.append(
                    {
                        "doc_id": doc.get("doc_id"),
                        "filename": doc.get("filename", ""),
                        "similarity": 100.0,
                        "similar_segments": [
                            {
                                "text1_segment": (query_text or "")[:pc],
                                "text2_segment": text[:pc],
                                "similarity": 100.0,
                            }
                        ],
                    }
                )
                continue
            text_sim = similarity_service.calculate_similarity(query_text, text)
            try:
                chunks = _split_text(text, max_chars=chunk_chars)
                candidates = (chunks[:max_chunks] if chunks else [text[:10000] if text else ""])
                reranked = reranker.rerank(query_text, candidates)
                reranker_score = max((float(r.score) for r in reranked), default=0.0) if reranked else 0.0
                score = alpha * reranker_score + (1 - alpha) * text_sim
                need_llm = abs(reranker_score - text_sim) > disagree_threshold
                if eff_use_llm and llm_client and need_llm:
                    try:
                        from app.plagiarism.llm_judge import LLMJudge
                        j = LLMJudge(llm_client=llm_client).judge(query_text, text, mode="final_review")
                        score = j.similarity_score
                        used_layers["llm_judge"] = True
                    except Exception:
                        pass
                segs = similarity_service.find_similar_segments(query_text, text) if score >= overall_min_sim else []
                results.append({
                    "doc_id": doc.get("doc_id"),
                    "filename": doc.get("filename", ""),
                    "similarity": round(score * 100, 2),
                    "similar_segments": [{"text1_segment": s["text1_segment"], "text2_segment": s["text2_segment"], "similarity": s["similarity"]} for s in segs],
                })
                try:
                    logger.info(
                        "batch doc_id=%s, reranker=%.3f, text_sim=%.3f, alpha=%.2f, final=%.3f",
                        str(doc.get("doc_id")),
                        reranker_score,
                        text_sim,
                        alpha,
                        score,
                    )
                except Exception:
                    pass
            except Exception:
                segs = similarity_service.find_similar_segments(query_text, text) if text_sim >= overall_min_sim else []
                results.append({
                    "doc_id": doc.get("doc_id"),
                    "filename": doc.get("filename", ""),
                    "similarity": round(text_sim * 100, 2),
                    "similar_segments": [{"text1_segment": s["text1_segment"], "text2_segment": s["text2_segment"], "similarity": s["similarity"]} for s in segs],
                })
    except Exception:
        used_layers["reranker"] = False
        used_layers["fallback_similarity"] = True
        return _run_similarity_fallback(query_text, comparison_docs, similarity_service), used_layers
    for r in results:
        r["similar_segments"] = _gate_similar_segments(
            r.get("similar_segments"), similarity_service
        )
    results.sort(key=lambda x: x["similarity"], reverse=True)
    return results, used_layers


def run_pipeline(
    query_text: str,
    comparison_docs: List[Dict[str, Any]],
    similarity_service: Any,
    query_sentences: Optional[List[Any]] = None,
    llm_client: Optional[LLMClient] = None,
    llm_query_text_full: Optional[str] = None,
    llm_doc_texts_full: Optional[Dict[str, str]] = None,
    batch_mode: bool = False,
    use_vector: Optional[bool] = None,
    use_reranker: Optional[bool] = None,
    use_llm_judge: Optional[bool] = None,
    layer_seconds: Optional[Dict[str, float]] = None,
    pairwise_in_memory: bool = False,
    pairwise_embed_cache: Optional[Dict[str, Tuple[List[str], Any]]] = None,
    pairwise_query_side_key: Optional[str] = None,
    pairwise_prebuilt_by_paper: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    pairwise_peer_simhashes: Optional[Dict[str, int]] = None,
    use_dual_embedding: Optional[bool] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, bool]]:
    """
    comparison_docs: list of { "doc_id": str, "filename": str, "text": str }
    batch_mode: 批量文件互查时使用，跳过指纹、向量，仅用 reranker + 文本相似度
    pairwise_in_memory: 两篇均为本次上传、未入向量库时，跳过库指纹与 Milvus，先按 pairwise_peer_simhashes 做 SimHash 粗筛，再对候选切块做 BGE+重排（与单文件层序一致）
    pairwise_peer_simhashes: 批量互查时各篇 filename -> SimHash（与 FingerprintIndex 同源算法），供两两粗筛
    pairwise_embed_cache: 批量互查时按文件名预计算的 (切块列表, 向量矩阵)，避免每对重复 BGE 编码。
    pairwise_query_side_key: 当前 query 侧在 cache 中的键（与 comparison_docs[].filename 一致用原始文件名）。
    pairwise_prebuilt_by_paper: doc_id -> 临时向量池按篇排除自身后的 [{text, score}, ...]。
    返回 (results, used_layers)，used_layers 表示各层是否实际参与（含回退为纯文本时）。
    layer_seconds: 若传入，则写入 fingerprint / vector_init_and_search / reranker_llm_postprocess 分段耗时（秒）。
    """
    if batch_mode:
        return _run_batch_pipeline(
            query_text,
            comparison_docs,
            similarity_service,
            llm_client,
            use_reranker=use_reranker,
            use_llm_judge=use_llm_judge,
        )

    overall_min_sim = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
    fast_path_boost: Dict[str, float] = {}
    # 记录哪些 doc 在本次流水线里已经成功走完 LLM 终审，
    # 后续不再用 text_sim/reranker_max 做 “max 融合” 或指纹展示加成，以避免语义冲突。
    llm_judged_docs: Set[str] = set()
    candidate_docs = comparison_docs
    candidate_ids: Optional[set] = None
    used_layers: Dict[str, bool] = {
        "fingerprint": False,
        "vector": False,
        "reranker": False,
        "llm_judge": False,
        "fallback_similarity": False,
    }
    fp_begin: Optional[float] = None
    if settings.PLAGIARISM_USE_FINGERPRINT and not pairwise_in_memory:
        fp_begin = time.perf_counter()
        try:
            from app.plagiarism.fingerprint import FingerprintIndex
            db = getattr(similarity_service, "db", None)
            if db is None:
                raise FingerprintIndexError("SimilarityService 缺少 db，无法进行指纹粗筛")
            fp = FingerprintIndex(db)
            query_doc_hashes: Set[int] = set()
            if query_sentences:
                hs = fp.get_simhash_for_doc(query_sentences)
                if hs:
                    query_doc_hashes.add(int(hs))
            if (query_text or "").strip():
                hp = fp.simhash_plain_text(query_text)
                if hp:
                    query_doc_hashes.add(int(hp))
            candidate_ids = None
            if query_doc_hashes:
                candidate_ids = set()
                for h in query_doc_hashes:
                    candidate_ids |= set(fp.find_candidates(h))
            if candidate_ids:
                candidate_docs = [d for d in comparison_docs if str(d.get("doc_id", "")) in candidate_ids]
                used_layers["fingerprint"] = True
                logger.info(
                    "fingerprint: hashes=%d candidates=%d passed=%d",
                    len(query_doc_hashes),
                    len(candidate_ids),
                    len(candidate_docs),
                )
                fast_threshold = getattr(settings, "PLAGIARISM_FINGERPRINT_FAST_TEXTSIM_THRESHOLD", 0.99) or 0.99
                for d in candidate_docs:
                    pid = str(d.get("doc_id", ""))
                    stored = fp.get_simhash_by_paper_id(pid)
                    if stored is None:
                        continue
                    if int(stored) not in query_doc_hashes:
                        continue
                    text = d.get("text") or ""
                    text_sim = similarity_service.calculate_similarity(query_text, text)
                    if text_sim >= fast_threshold:
                        prev = fast_path_boost.get(pid, 0.0)
                        if text_sim > prev:
                            fast_path_boost[pid] = text_sim
                if fast_path_boost:
                    try:
                        logger.info(
                            "fingerprint fastpath boost: n=%d, textsim_threshold=%.3f (continue pipeline)",
                            len(fast_path_boost),
                            fast_threshold,
                        )
                    except Exception:
                        pass
                if not candidate_docs:
                    try:
                        logger.info(
                            "fingerprint: index candidate ids not in comparison_docs, text similarity fallback",
                        )
                    except Exception:
                        pass
                    used_layers["fallback_similarity"] = True
                    used_layers["fingerprint_no_candidates"] = True
                    if layer_seconds is not None and fp_begin is not None:
                        layer_seconds["fingerprint"] = round(time.perf_counter() - fp_begin, 3)
                        layer_seconds["vector_init_and_search"] = 0.0
                        layer_seconds["reranker_llm_postprocess"] = 0.0
                    return _run_similarity_fallback(
                        query_text, comparison_docs, similarity_service
                    ), used_layers
            elif query_doc_hashes:
                used_layers["fingerprint"] = True
                used_layers["fingerprint_no_candidates"] = True
                candidate_ids = None
                try:
                    logger.info(
                        "fingerprint no candidates, continue with full vector search",
                    )
                except Exception:
                    pass
        except (FingerprintIndexError, Exception) as e:
            logger.warning("fingerprint layer failed, using all docs: %s", str(e))

    elif (
        settings.PLAGIARISM_USE_FINGERPRINT
        and pairwise_in_memory
        and pairwise_peer_simhashes
    ):
        fp_begin = time.perf_counter()
        try:
            from app.plagiarism.fingerprint import FingerprintIndex
            from app.plagiarism.fingerprint.index import _hamming

            db = getattr(similarity_service, "db", None)
            if db is None:
                raise FingerprintIndexError("SimilarityService 缺少 db，无法进行指纹粗筛")
            fp = FingerprintIndex(db)
            query_doc_hashes: Set[int] = set()
            if query_sentences:
                hs = fp.get_simhash_for_doc(query_sentences)
                if hs:
                    query_doc_hashes.add(int(hs))
            if (query_text or "").strip():
                hp = fp.simhash_plain_text(query_text)
                if hp:
                    query_doc_hashes.add(int(hp))
            thr = int(fp.simhash_threshold)
            filtered_cd: List[Dict[str, Any]] = []
            for d in comparison_docs:
                fn = str(d.get("filename") or "")
                peer_h = pairwise_peer_simhashes.get(fn)
                if peer_h is None:
                    filtered_cd.append(d)
                    continue
                peer_hi = int(peer_h)
                if peer_hi == 0:
                    filtered_cd.append(d)
                    continue
                if not query_doc_hashes:
                    filtered_cd.append(d)
                    continue
                if any(_hamming(int(qh), peer_hi) <= thr for qh in query_doc_hashes):
                    filtered_cd.append(d)
            if filtered_cd:
                candidate_docs = filtered_cd
                used_layers["fingerprint"] = True
                logger.info(
                    "pairwise fingerprint: query_hashes=%d comparison_docs=%d passed=%d",
                    len(query_doc_hashes),
                    len(comparison_docs),
                    len(filtered_cd),
                )
            else:
                # 与单篇「指纹在库中无候选 → 仍走全文向量+重排」对齐：互查两两 SimHash 未过阈值时
                # 不得在此退回纯字面，否则批量互查与单篇流水线能力不一致。
                used_layers["fingerprint"] = True
                used_layers["fingerprint_no_candidates"] = True
                candidate_docs = comparison_docs
                try:
                    logger.info(
                        "pairwise fingerprint: no peer within SimHash threshold; "
                        "continue full vector+rerank (aligned with single-doc pipeline)",
                    )
                except Exception:
                    pass
        except (FingerprintIndexError, Exception) as e:
            logger.warning("pairwise fingerprint failed, using all comparison docs: %s", str(e))

    if layer_seconds is not None:
        if fp_begin is not None:
            layer_seconds["fingerprint"] = round(time.perf_counter() - fp_begin, 3)
        else:
            layer_seconds["fingerprint"] = 0.0

    eff_use_vector = settings.PLAGIARISM_USE_VECTOR if use_vector is None else bool(use_vector)
    eff_use_reranker = settings.PLAGIARISM_USE_RERANKER if use_reranker is None else bool(use_reranker)
    eff_use_llm = settings.PLAGIARISM_USE_LLM_JUDGE if use_llm_judge is None else bool(use_llm_judge)
    eff_use_dual = getattr(settings, "PLAGIARISM_USE_DUAL_EMBEDDING", False) if use_dual_embedding is None else bool(use_dual_embedding)
    try:
        logger.info(
            "pipeline toggles: vector=%s, reranker=%s, llm_judge=%s, pairwise_in_memory=%s, dual=%s",
            eff_use_vector,
            eff_use_reranker,
            eff_use_llm,
            pairwise_in_memory,
            eff_use_dual,
        )
    except Exception:
        pass

    if not eff_use_vector or not eff_use_reranker:
        used_layers["fallback_similarity"] = True
        logger.info(
            "pipeline: vector/reranker disabled (vector=%s, reranker=%s), using similarity fallback",
            eff_use_vector,
            eff_use_reranker,
        )
        if layer_seconds is not None:
            layer_seconds["vector_init_and_search"] = 0.0
            layer_seconds["reranker_llm_postprocess"] = 0.0
        return _run_similarity_fallback(query_text, candidate_docs, similarity_service), used_layers

    t_vec_start = time.perf_counter()
    try:
        from app.plagiarism.embedding import EmbeddingService
        from app.plagiarism.vector_index import VectorIndex
        from app.plagiarism.reranker import RerankerService

        if eff_use_dual:
            from app.plagiarism.embedding.service import DualEmbeddingService
            from app.plagiarism.vector_index.index import DualVectorIndex
            from app.plagiarism.fusion import DualModelVoter
            emb = DualEmbeddingService()
            vi = DualVectorIndex()
            voter = DualModelVoter()
        else:
            emb = EmbeddingService()
            vi = VectorIndex()
            voter = None

        reranker = RerankerService()
    except Exception as e:
        logger.warning("pipeline layers init failed, fallback to similarity: %s", str(e))
        used_layers["fallback_similarity"] = True
        if layer_seconds is not None:
            layer_seconds["vector_init_and_search"] = round(time.perf_counter() - t_vec_start, 3)
            layer_seconds["reranker_llm_postprocess"] = 0.0
        return _run_similarity_fallback(query_text, candidate_docs, similarity_service), used_layers

    vector_chunk_max_chars = getattr(settings, "PLAGIARISM_VECTOR_QUERY_CHUNK_MAX_CHARS", 1500)
    by_paper: Dict[str, List[Dict]] = {}
    if pairwise_in_memory:
        if layer_seconds is not None:
            layer_seconds["vector_init_and_search"] = round(time.perf_counter() - t_vec_start, 3)
        use_pe = bool(getattr(settings, "PLAGIARISM_PAIRWISE_IN_MEMORY_EMBEDDING", True))
        # 互查不经 Milvus，但 use_pe 时仍用 BGE 对块做内积排序，语义上与单篇「向量召回」同级
        used_layers["vector"] = use_pe
        top_k_cap = max(1, int(getattr(settings, "PLAGIARISM_VECTOR_TOP_K", 20) or 20))
        max_score = max(1, int(getattr(settings, "PLAGIARISM_PAIRWISE_MAX_DOC_CHUNKS_TO_SCORE", 120) or 120))
        for d in candidate_docs:
            pid = str(d.get("doc_id"))
            t = d.get("text") or ""
            if (
                pairwise_prebuilt_by_paper is not None
                and pid in pairwise_prebuilt_by_paper
            ):
                by_paper[pid] = [dict(x) for x in (pairwise_prebuilt_by_paper[pid] or [])]
                continue
            if use_pe:
                doc_fn = str(d.get("filename") or "")
                qk = pairwise_query_side_key or ""
                if (
                    pairwise_embed_cache
                    and qk
                    and doc_fn
                    and qk in pairwise_embed_cache
                    and doc_fn in pairwise_embed_cache
                ):
                    qc, qv = pairwise_embed_cache[qk]
                    dc, dv = pairwise_embed_cache[doc_fn]
                    by_paper[pid] = _pairwise_from_cached_chunks_vecs(
                        qc, qv, dc, dv, top_k_cap, max_score
                    )
                else:
                    by_paper[pid] = _pairwise_doc_chunks_with_ip_scores(
                        emb, query_text, t, vector_chunk_max_chars, top_k_cap
                    )
            else:
                chunks = _split_text(t, max_chars=vector_chunk_max_chars)
                cand_chunks = chunks[:top_k_cap] if chunks else ([t[:10000]] if t.strip() else [])
                by_paper[pid] = [{"text": ch, "score": 0.45} for ch in cand_chunks]
    else:
        try:
            filter_ids = candidate_ids if (candidate_ids and len(candidate_ids) > 0) else None
            query_chunks = _split_text(query_text, max_chars=vector_chunk_max_chars)

            if eff_use_dual and voter is not None:
                results_1, results_2 = vi.search_both(
                    query_chunks,
                    top_k=settings.PLAGIARISM_VECTOR_TOP_K,
                    filter_ids=filter_ids,
                )
                vote_results = voter.merge_candidates(results_1, results_2)
                for pid, vote in vote_results.items():
                    by_paper[pid] = [
                        {"text": seg["text"], "score": seg["score"]}
                        for seg in vote.segments
                    ]
                used_layers["vector"] = True
                used_layers["dual_embedding"] = True
                logger.info(
                    "dual embedding search: model_1_results=%d, model_2_results=%d, merged=%d",
                    len(results_1), len(results_2), len(vote_results),
                )
            else:
                vector_results = vi.search_multi_texts(
                    query_chunks,
                    top_k=settings.PLAGIARISM_VECTOR_TOP_K,
                    filter_ids=filter_ids,
                )
                used_layers["vector"] = True

                for r in vector_results:
                    pid = r.paper_id
                    if pid not in by_paper:
                        by_paper[pid] = []
                    by_paper[pid].append({"text": r.text, "score": r.score})

            if layer_seconds is not None:
                layer_seconds["vector_init_and_search"] = round(time.perf_counter() - t_vec_start, 3)
        except (VectorIndexError, Exception) as e:
            logger.warning("vector search failed, fallback to similarity: %s", str(e))
            used_layers["fallback_similarity"] = True
            if layer_seconds is not None:
                layer_seconds["vector_init_and_search"] = round(time.perf_counter() - t_vec_start, 3)
                layer_seconds["reranker_llm_postprocess"] = 0.0
            return _run_similarity_fallback(query_text, candidate_docs, similarity_service), used_layers

    t_rr0 = time.perf_counter()
    doc_id_to_doc = {str(d.get("doc_id")): d for d in candidate_docs}
    results = []
    for paper_id, segments in by_paper.items():
        doc = doc_id_to_doc.get(paper_id)
        if not doc:
            continue
        doc_id_str = str(doc.get("doc_id", ""))
        llm_judged_for_doc = False
        doc_text = doc.get("text") or ""
        if getattr(similarity_service, "texts_near_duplicate", None) and similarity_service.texts_near_duplicate(
            query_text, doc_text
        ):
            pc = int(
                getattr(settings, "PLAGIARISM_SELF_CHECK_PREVIEW_CHARS", 1200) or 1200
            )
            results.append(
                {
                    "doc_id": doc.get("doc_id"),
                    "filename": doc.get("filename", ""),
                    "similarity": 100.0,
                    "similar_segments": [
                        {
                            "text1_segment": (query_text or "")[:pc],
                            "text2_segment": doc_text[:pc],
                            "similarity": 100.0,
                        }
                    ],
                    "lexical_similarity": 100.0,
                    "reranker_max_similarity": 100.0,
                }
            )
            try:
                logger.info(
                    "pipeline near-duplicate shortcut doc_id=%s (skip vector/rerank path)",
                    paper_id,
                )
            except Exception:
                pass
            continue
        max_rerank = getattr(settings, "PLAGIARISM_RERANKER_MAX_CANDIDATES", 16) or 16
        hard_cap = getattr(settings, "PLAGIARISM_RERANKER_MAX_CANDIDATES_HARD_CAP", None)
        if hard_cap is not None and int(hard_cap) > 0:
            max_rerank = min(int(max_rerank), int(hard_cap))
        segments = sorted(
            segments,
            key=lambda x: float(x.get("score") or 0),
            reverse=True,
        )
        pool = segments[: max_rerank * 2]
        filtered_segs = [s for s in pool if not _looks_like_bibliography_chunk(s.get("text") or "")]
        use_segs = filtered_segs[:max_rerank] if filtered_segs else segments[:max_rerank]
        candidates_texts = [s["text"] for s in use_segs]
        vec_min_rr = float(
            getattr(settings, "PLAGIARISM_VECTOR_MIN_FOR_RERANK", 0.0) or 0.0
        )
        if vec_min_rr > 0 and use_segs:
            max_vec = max(float(s.get("score") or 0) for s in use_segs)
            if max_vec < vec_min_rr:
                sim = similarity_service.calculate_similarity(
                    query_text, doc.get("text") or ""
                )
                overall_min_sim = getattr(
                    settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15
                )
                segs = (
                    similarity_service.find_similar_segments(
                        query_text, doc.get("text") or ""
                    )
                    if sim >= overall_min_sim
                    else []
                )
                rs = round(sim * 100, 2)
                results.append(
                    {
                        "doc_id": doc.get("doc_id"),
                        "filename": doc.get("filename", ""),
                        "similarity": rs,
                        "similar_segments": [
                            {
                                "text1_segment": s["text1_segment"],
                                "text2_segment": s["text2_segment"],
                                "similarity": s["similarity"],
                            }
                            for s in segs
                        ],
                        "lexical_similarity": rs,
                        "reranker_max_similarity": 0.0,
                    }
                )
                continue
        if not candidates_texts:
            sim = similarity_service.calculate_similarity(query_text, doc.get("text") or "")
            overall_min_sim = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
            segs = similarity_service.find_similar_segments(query_text, doc.get("text") or "") if sim >= overall_min_sim else []
            rs = round(sim * 100, 2)
            results.append({
                "doc_id": doc.get("doc_id"),
                "filename": doc.get("filename", ""),
                "similarity": rs,
                "similar_segments": [{"text1_segment": s["text1_segment"], "text2_segment": s["text2_segment"], "similarity": s["similarity"]} for s in segs],
                "lexical_similarity": rs,
                "reranker_max_similarity": 0.0,
            })
            continue
        try:
            reranked = reranker.rerank(query_text, candidates_texts)
        except (RerankerError, Exception) as e:
            logger.warning("reranker failed for doc %s: %s", paper_id, str(e))
            used_layers["fallback_similarity"] = True
            sim = similarity_service.calculate_similarity(query_text, doc.get("text") or "")
            overall_min_sim = getattr(settings, "PLAGIARISM_SIMILAR_SEGMENTS_OVERALL_MIN_SIM", 0.15)
            segs = similarity_service.find_similar_segments(query_text, doc.get("text") or "") if sim >= overall_min_sim else []
            rs = round(sim * 100, 2)
            results.append({
                "doc_id": doc.get("doc_id"),
                "filename": doc.get("filename", ""),
                "similarity": rs,
                "similar_segments": [{"text1_segment": s["text1_segment"], "text2_segment": s["text2_segment"], "similarity": s["similarity"]} for s in segs],
                "lexical_similarity": rs,
                "reranker_max_similarity": 0.0,
            })
            continue
        used_layers["reranker"] = True
        top_scores_n = getattr(settings, "PLAGIARISM_RERANKER_TOP_SCORES_FOR_MAX_N", 5)
        top_scores = [r.score for r in (reranked[:top_scores_n] or [])]
        reranker_max = max(top_scores) if top_scores else 0.0
        text_sim = similarity_service.calculate_similarity(query_text, doc.get("text") or "")
        alpha = getattr(settings, "PLAGIARISM_RERANKER_ALPHA", 0.6) or 0.6
        score = alpha * reranker_max + (1 - alpha) * text_sim
        disagree_threshold = getattr(settings, "PLAGIARISM_LLM_DISAGREE_THRESHOLD", 0.2) or 0.2
        need_llm = (
            score >= reranker.low_threshold and score <= reranker.high_threshold
        ) or abs(reranker_max - text_sim) > disagree_threshold
        if eff_use_llm and llm_client is not None and need_llm:
                try:
                    from app.plagiarism.llm_judge import LLMJudge
                    from app.core.file_processor.processor import FileProcessor
                    judge = LLMJudge(llm_client=llm_client)
                    source_for_llm = llm_query_text_full if llm_query_text_full is not None else query_text
                    target_for_llm = None
                    if llm_doc_texts_full:
                        target_for_llm = llm_doc_texts_full.get(str(doc.get("doc_id", "")))
                    if target_for_llm is None and doc.get("file_path"):
                        try:
                            fp = FileProcessor()
                            target_for_llm = fp.extract_text_from_document(str(doc.get("file_path")), start_from_page=1)
                        except Exception:
                            target_for_llm = None
                    if target_for_llm is None:
                        target_for_llm = doc.get("text", "")
                    j = judge.judge(source_for_llm, target_for_llm, mode="final_review")
                    score = j.similarity_score
                    used_layers["llm_judge"] = True
                    llm_judged_for_doc = True
                    llm_judged_docs.add(doc_id_str)
                except (LLMJudgeError, Exception):
                    pass
        if not llm_judged_for_doc:
            blended = float(alpha) * float(reranker_max) + (1.0 - float(alpha)) * float(text_sim)
            if getattr(settings, "PLAGIARISM_SCORE_CALIBRATION_ENABLED", True):
                gap = float(reranker_max) - float(text_sim)
                thr = float(
                    getattr(settings, "PLAGIARISM_SCORE_SEMANTIC_LEXICAL_GAP_THRESHOLD", 0.42) or 0.42
                )
                bonus = float(getattr(settings, "PLAGIARISM_SCORE_LEXICAL_CEILING_BONUS", 0.30) or 0.30)
                wlex = float(
                    getattr(settings, "PLAGIARISM_SCORE_LEXICAL_WEIGHT_IN_CAP", 0.45) or 0.45
                )
                if gap >= thr:
                    ceiling = float(text_sim) + bonus + wlex * float(text_sim)
                    score = min(max(blended, float(text_sim)), ceiling)
                else:
                    score = max(blended, float(text_sim), float(reranker_max))
            else:
                score = max(float(score), float(text_sim), float(reranker_max))
        # 片段展示（用户友好版）：
        # 对每个 reranker 候选块 cand_text，先在 query_text 上找“最匹配的 query 子块 best_q”，
        # 再用 find_similar_segments(best_q, cand_text) 做局部对齐，避免拼接文本导致证据错位。
        similar_segments: List[Dict[str, Any]] = []
        if reranked and score >= overall_min_sim:
            try:
                from app.plagiarism.preprocess.sentence_splitter import split_into_sentences

                # 复用与 reranker 类似的切块逻辑：尽量不超过 max_chars
                query_chunks: List[str] = []
                sentences = split_into_sentences(query_text or "")
                current = ""
                max_chars = getattr(settings, "PLAGIARISM_EVIDENCE_MAX_CHARS", 1500)
                for sent in sentences:
                    if len(current) + len(sent) <= max_chars:
                        current += sent
                    else:
                        if current:
                            query_chunks.append(current)
                        current = sent
                if current:
                    query_chunks.append(current)
                if not query_chunks:
                    query_chunks = [query_text[:max_chars]]

                if pairwise_in_memory:
                    bmc = getattr(settings, "PLAGIARISM_BATCH_PAIRWISE_RERANK_MAX_QUERY_CHUNKS", None)
                    bmc_i = int(bmc) if bmc is not None else 0
                    if bmc_i > 0:
                        max_chunks = bmc_i
                    else:
                        max_chunks = getattr(settings, "PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS", 5) or 5
                else:
                    max_chunks = getattr(settings, "PLAGIARISM_RERANKER_MAX_QUERY_CHUNKS", 5) or 5
                query_chunks = query_chunks[:max_chunks]

                max_segments_per_doc = getattr(settings, "PLAGIARISM_EVIDENCE_MAX_SEGMENTS_PER_DOC", 10)
                top_n = getattr(settings, "PLAGIARISM_EVIDENCE_TOP_CANDIDATES", 10)
                top_rerank_results = []
                for r in (reranked[:top_n] or []):
                    if not r or getattr(r, "text", None) is None:
                        continue
                    top_rerank_results.append(r)

                seen_key = set()
                ev_preview = int(getattr(settings, "PLAGIARISM_EVIDENCE_PREVIEW_CHARS", 300) or 300)
                ev_t1_preview = max(ev_preview * 2, 200)
                ev_t2_each = max(ev_preview * 3, 400)
                direct_rerank_ge = float(
                    getattr(settings, "PLAGIARISM_EVIDENCE_USE_DIRECT_WHEN_RERANK_GE", 0.82) or 0.82
                )
                skip_windows_strong = float(
                    getattr(
                        settings,
                        "PLAGIARISM_EVIDENCE_SKIP_WINDOWS_WHEN_STRONG_DOC",
                        0.92,
                    )
                    or 0.92
                )
                min_pairwise = float(
                    getattr(settings, "PLAGIARISM_EVIDENCE_MIN_PAIRWISE_SIM", 0.32) or 0.32
                )
                win_min_rr = float(
                    getattr(settings, "PLAGIARISM_EVIDENCE_WINDOWS_MIN_RERANK_SCORE", 0.22)
                    or 0.22
                )
                for r in top_rerank_results:
                    cand_text = r.text
                    cand_score = float(getattr(r, "score", 0.0) or 0.0)
                    if cand_score < win_min_rr and cand_score < direct_rerank_ge:
                        continue

                    # 直接使用 reranker 命中的最大分 query_chunk，避免 evidence 漂移
                    best_q = getattr(r, "query_chunk_text", None) or ""
                    best_sim = 0.0
                    if best_q.strip():
                        best_sim = similarity_service.calculate_similarity(best_q, cand_text)
                    else:
                        # 兼容：如果旧 reranker 没有返回 query_chunk_text，则退回本地计算 best_q
                        best_q = None
                        for qc in query_chunks:
                            sim = similarity_service.calculate_similarity(qc, cand_text)
                            if sim > best_sim:
                                best_sim = sim
                                best_q = qc
                        if not best_q:
                            continue

                    display_sim = max(best_sim, cand_score)
                    if display_sim < getattr(settings, "PLAGIARISM_EVIDENCE_MIN_DISPLAY_SIM", 0.03):
                        continue

                    if cand_score >= direct_rerank_ge:
                        # 与 CrossEncoder 对齐的 query 块直接截断展示，避免 _pick_query_snippet 选错句导致「高分+文本无关」
                        t1 = (best_q or "")[:ev_t1_preview]
                        t2 = cand_text[:ev_t2_each]
                        if t1.strip() and t2.strip():
                            lex_pair = float(
                                similarity_service.calculate_similarity(t1, t2)
                            )
                            min_lex = float(
                                getattr(
                                    settings,
                                    "PLAGIARISM_EVIDENCE_DIRECT_MIN_LEXPAIR",
                                    0.10,
                                )
                                or 0.10
                            )
                            if lex_pair < min_lex:
                                continue
                            cap_extra = float(
                                getattr(
                                    settings,
                                    "PLAGIARISM_EVIDENCE_DISPLAY_SEMANTIC_LEXICAL_GAP_CAP",
                                    0.14,
                                )
                                or 0.14
                            )
                            display_01 = min(
                                float(cand_score), float(lex_pair) + cap_extra
                            )
                            dedup_prefix_chars = getattr(
                                settings, "PLAGIARISM_EVIDENCE_DEDUP_PREFIX_CHARS", 80
                            )
                            key = (t1[:dedup_prefix_chars] + "||" + t2[:dedup_prefix_chars])
                            if key not in seen_key:
                                seen_key.add(key)
                                similar_segments.append(
                                    {
                                        "text1_segment": t1,
                                        "text2_segment": t2,
                                        "similarity": round(display_01 * 100.0, 2),
                                        "position1": None,
                                        "position2": None,
                                    }
                                )
                                if len(similar_segments) >= max_segments_per_doc:
                                    break
                                continue
                            continue

                    if (
                        float(reranker_max) >= skip_windows_strong
                        and similar_segments
                        and cand_score < direct_rerank_ge
                    ):
                        continue

                    segs = similarity_service.find_similar_segments(
                        best_q,
                        cand_text,
                        min_length=getattr(
                            settings,
                            "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_MIN_LENGTH_RELAX",
                            10,
                        ),
                        threshold=getattr(
                            settings,
                            "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_THRESHOLD_RELAX",
                            0.08,
                        ),
                        overall_min_sim=getattr(
                            settings,
                            "PLAGIARISM_EVIDENCE_FIND_SEGMENTS_OVERALL_MIN_SIM_RELAX",
                            0.0,
                        ),
                    ) or []

                    dedup_prefix_chars = getattr(settings, "PLAGIARISM_EVIDENCE_DEDUP_PREFIX_CHARS", 80)
                    local_quality_min_pct = getattr(settings, "PLAGIARISM_EVIDENCE_LOCAL_SEG_MIN_QUALITY_PCT", 25.0)
                    if segs:
                        original_segs = segs
                        segs = [
                            s
                            for s in segs
                            if float(s.get("similarity", 0.0) or 0.0) >= local_quality_min_pct
                        ]
                        if not segs:
                            segs = original_segs

                    if segs:
                        for s in segs:
                            if len(similar_segments) >= max_segments_per_doc:
                                break
                            t1 = s.get("text1_segment", "") or ""
                            t2 = s.get("text2_segment", "") or ""
                            t1 = _clip_evidence_text1_against_candidate(t1, cand_text, similarity_service)
                            pair_w = float(similarity_service.calculate_similarity(t1, t2))
                            if pair_w < min_pairwise:
                                continue
                            key = (t1[:dedup_prefix_chars] + "||" + t2[:dedup_prefix_chars])
                            if key in seen_key:
                                continue
                            seen_key.add(key)
                            seg_lex_pct = float(s.get("similarity", 0) or 0)
                            cap_extra = float(
                                getattr(
                                    settings,
                                    "PLAGIARISM_EVIDENCE_DISPLAY_SEMANTIC_LEXICAL_GAP_CAP",
                                    0.14,
                                )
                                or 0.14
                            )
                            show_pct = min(
                                cand_score * 100.0,
                                max(seg_lex_pct, pair_w * 100.0)
                                + cap_extra * 100.0,
                            )
                            similar_segments.append(
                                {
                                    "text1_segment": t1,
                                    "text2_segment": t2,
                                    "similarity": round(show_pct, 2),
                                    "position1": s.get("position1"),
                                    "position2": s.get("position2"),
                                }
                            )

                    if len(similar_segments) >= max_segments_per_doc:
                        break
            except Exception:
                similar_segments = []

            if bool(getattr(settings, "PLAGIARISM_EVIDENCE_ENABLE_RELAXED_FALLBACK", False)):
                _skip_relaxed = float(
                    getattr(settings, "PLAGIARISM_EVIDENCE_SKIP_WINDOWS_WHEN_STRONG_DOC", 0.92) or 0.92
                )
                if not (
                    float(reranker_max) >= _skip_relaxed
                    and similar_segments
                ):
                    full_doc_text = doc.get("text") or ""
                    similar_segments = _merge_with_relaxed_full_doc_segments(
                        similarity_service,
                        query_text,
                        full_doc_text,
                        similar_segments,
                        getattr(settings, "PLAGIARISM_EVIDENCE_MAX_SEGMENTS_PER_DOC", 10),
                    )
            min_rerank_fb = getattr(settings, "PLAGIARISM_EVIDENCE_RERANK_FALLBACK_MIN_SCORE", 0.35) or 0.35
            if (
                not similar_segments
                and reranked
                and float(reranker_max) >= float(min_rerank_fb)
            ):
                similar_segments = _evidence_segments_from_rerank(
                    reranked,
                    query_text,
                    getattr(settings, "PLAGIARISM_EVIDENCE_MAX_SEGMENTS_PER_DOC", 10),
                    similarity_service,
                )
        results.append({
            "doc_id": doc.get("doc_id"),
            "filename": doc.get("filename", ""),
            "similarity": round(score * 100, 2),
            "similar_segments": similar_segments,
            "lexical_similarity": round(text_sim * 100, 2),
            "reranker_max_similarity": round(reranker_max * 100, 2),
        })
        try:
            logger.info(
                "doc_id=%s, reranker_max=%.3f, text_sim=%.3f, alpha=%.2f, final=%.3f",
                paper_id,
                reranker_max,
                text_sim,
                alpha,
                score,
            )
        except Exception:
            pass

    min_vec_miss = getattr(settings, "PLAGIARISM_VECTOR_MISS_MIN_DISPLAY_SIM", 0.05) or 0.05
    seen_ids = {str(r["doc_id"]) for r in results}
    for doc in candidate_docs:
        pid = str(doc.get("doc_id", ""))
        if pid in seen_ids:
            continue
        doc_text = doc.get("text") or ""
        if getattr(similarity_service, "texts_near_duplicate", None) and similarity_service.texts_near_duplicate(
            query_text, doc_text
        ):
            pc = int(
                getattr(settings, "PLAGIARISM_SELF_CHECK_PREVIEW_CHARS", 1200) or 1200
            )
            results.append(
                {
                    "doc_id": doc.get("doc_id"),
                    "filename": doc.get("filename", ""),
                    "similarity": 100.0,
                    "similar_segments": [
                        {
                            "text1_segment": (query_text or "")[:pc],
                            "text2_segment": doc_text[:pc],
                            "similarity": 100.0,
                        }
                    ],
                    "lexical_similarity": 100.0,
                    "reranker_max_similarity": 100.0,
                }
            )
            seen_ids.add(pid)
            continue
        sim = similarity_service.calculate_similarity(query_text, doc_text)
        if sim < min_vec_miss:
            continue
        segs = similarity_service.find_similar_segments(query_text, doc.get("text") or "") if sim >= overall_min_sim else []
        rs = round(sim * 100, 2)
        results.append({
            "doc_id": doc.get("doc_id"),
            "filename": doc.get("filename", ""),
            "similarity": rs,
            "similar_segments": [{"text1_segment": s["text1_segment"], "text2_segment": s["text2_segment"], "similarity": s["similarity"]} for s in segs],
            "lexical_similarity": rs,
            "reranker_max_similarity": 0.0,
        })
        seen_ids.add(pid)
    for r in results:
        pid = str(r.get("doc_id", ""))
        if pid in llm_judged_docs:
            continue
        boost = fast_path_boost.get(pid)
        if boost is not None:
            cur = float(r.get("similarity", 0) or 0) / 100.0
            r["similarity"] = round(max(cur, boost) * 100.0, 2)
    for r in results:
        r["similar_segments"] = _gate_similar_segments(
            r.get("similar_segments"), similarity_service
        )
    if getattr(settings, "PLAGIARISM_SIMILARITY_CAP_WHEN_NO_SEGMENTS", True):
        extra_pp = float(getattr(settings, "PLAGIARISM_NO_EVIDENCE_MAX_SCORE_ABOVE_LEXICAL", 12.0) or 12.0)
        for r in results:
            pid = str(r.get("doc_id", ""))
            if pid in llm_judged_docs:
                continue
            segs = r.get("similar_segments") or []
            if segs:
                continue
            lex = r.get("lexical_similarity")
            if lex is None:
                continue
            cur = float(r.get("similarity", 0) or 0)
            capped = min(cur, float(lex) + extra_pp)
            r["similarity"] = round(capped, 2)
    results.sort(key=lambda x: x["similarity"], reverse=True)
    # 简要记录本次查重流水线实际使用了哪些层，便于调试
    try:
        logger.info(
            "pipeline layers used: fingerprint=%s, vector=%s, reranker=%s, llm_judge=%s, fallback_similarity=%s",
            used_layers["fingerprint"],
            used_layers["vector"],
            used_layers["reranker"],
            used_layers["llm_judge"],
            used_layers["fallback_similarity"],
        )
    except Exception:
        pass
    if layer_seconds is not None:
        layer_seconds["reranker_llm_postprocess"] = round(time.perf_counter() - t_rr0, 3)
    return results, used_layers


def run_pipeline_with_meta(
    query_text: str,
    comparison_docs: List[Dict[str, Any]],
    similarity_service: Any,
    query_sentences: Optional[List[Any]] = None,
    llm_client: Optional[LLMClient] = None,
    llm_query_text_full: Optional[str] = None,
    llm_doc_texts_full: Optional[Dict[str, str]] = None,
    batch_mode: bool = False,
    use_vector: Optional[bool] = None,
    use_reranker: Optional[bool] = None,
    use_llm_judge: Optional[bool] = None,
    pairwise_in_memory: bool = False,
    pairwise_embed_cache: Optional[Dict[str, Tuple[List[str], Any]]] = None,
    pairwise_query_side_key: Optional[str] = None,
    pairwise_prebuilt_by_paper: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    pairwise_peer_simhashes: Optional[Dict[str, int]] = None,
    use_dual_embedding: Optional[bool] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    与 run_pipeline 相同，但额外返回 pipeline_meta；used_layers 取自 run_pipeline / 批量分支的返回值。
    """
    t0 = time.perf_counter()
    layers_seconds: Dict[str, float] = {}

    def _with_timing(meta_in: Dict[str, Any]) -> Dict[str, Any]:
        m = dict(meta_in)
        m["timing"] = {
            "pipeline_seconds": round(time.perf_counter() - t0, 3),
            "layers_seconds": dict(layers_seconds),
        }
        return m

    eff_use_vector = settings.PLAGIARISM_USE_VECTOR if use_vector is None else bool(use_vector)
    eff_use_reranker = settings.PLAGIARISM_USE_RERANKER if use_reranker is None else bool(use_reranker)
    eff_use_llm = settings.PLAGIARISM_USE_LLM_JUDGE if use_llm_judge is None else bool(use_llm_judge)
    eff_use_dual = getattr(settings, "PLAGIARISM_USE_DUAL_EMBEDDING", False) if use_dual_embedding is None else bool(use_dual_embedding)

    meta: Dict[str, Any] = {
        "toggles": {"vector": eff_use_vector, "reranker": eff_use_reranker, "llm_judge": eff_use_llm, "dual_embedding": eff_use_dual},
        "used_layers": {},
        "used_layers": {},
        "fallback": False,
        "fallback_reason": None,
        "score_calibration": bool(getattr(settings, "PLAGIARISM_SCORE_CALIBRATION_ENABLED", True)),
    }

    # 批量互查：只受 reranker/llm 影响
    if batch_mode:
        if not eff_use_reranker:
            meta["fallback"] = True
            meta["fallback_reason"] = "reranker_disabled"
            results = _run_similarity_fallback(query_text, comparison_docs, similarity_service)
            meta["used_layers"] = {
                "fingerprint": False,
                "vector": False,
                "reranker": False,
                "llm_judge": False,
                "fallback_similarity": True,
            }
            return results, _with_timing(meta)
        results, batch_layers = _run_batch_pipeline(
            query_text,
            comparison_docs,
            similarity_service,
            llm_client,
            use_reranker=eff_use_reranker,
            use_llm_judge=eff_use_llm,
        )
        meta["used_layers"] = batch_layers
        meta["fallback"] = bool(batch_layers.get("fallback_similarity"))
        if meta["fallback"]:
            meta["fallback_reason"] = "batch_reranker_init_or_runtime_failed"
        return results, _with_timing(meta)

    # 单文件：如果 vector/reranker 任一关闭，直接回退
    if not eff_use_vector or not eff_use_reranker:
        meta["fallback"] = True
        meta["fallback_reason"] = "vector_or_reranker_disabled"
        results = _run_similarity_fallback(query_text, comparison_docs, similarity_service)
        meta["used_layers"] = {
            "fingerprint": bool(settings.PLAGIARISM_USE_FINGERPRINT and query_sentences),
            "vector": False,
            "reranker": False,
            "llm_judge": False,
            "fallback_similarity": True,
        }
        return results, _with_timing(meta)

    results, used_layers = run_pipeline(
        query_text,
        comparison_docs,
        similarity_service,
        query_sentences=query_sentences,
        llm_client=llm_client,
        llm_query_text_full=llm_query_text_full,
        llm_doc_texts_full=llm_doc_texts_full,
        batch_mode=False,
        use_vector=eff_use_vector,
        use_reranker=eff_use_reranker,
        use_llm_judge=eff_use_llm,
        layer_seconds=layers_seconds,
        pairwise_in_memory=pairwise_in_memory,
        pairwise_embed_cache=pairwise_embed_cache,
        pairwise_query_side_key=pairwise_query_side_key,
        pairwise_prebuilt_by_paper=pairwise_prebuilt_by_paper,
        pairwise_peer_simhashes=pairwise_peer_simhashes,
        use_dual_embedding=eff_use_dual,
    )
    meta["used_layers"] = used_layers
    meta["fallback"] = bool(used_layers.get("fallback_similarity"))
    if meta["fallback"] and not meta.get("fallback_reason"):
        meta["fallback_reason"] = "layer_init_search_or_rerank_failed"
    return results, _with_timing(meta)

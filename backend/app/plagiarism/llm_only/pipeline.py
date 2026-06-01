import hashlib
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import settings
from app.core.llm_integration.client import LLMClient
from app.plagiarism.llm_judge import LLMJudge
from app.utils.logger import get_logger

from .textutil import truncate_to_sentences

logger = get_logger("plagiarism_llm_only")


class _PairResultCache:
    def __init__(self, max_items: int) -> None:
        self._max = max(16, int(max_items))
        self._data: "OrderedDict[str, Tuple[float, str, str, float]]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[Tuple[float, str, str]]:
        with self._lock:
            if key not in self._data:
                return None
            sim, verdict, reasoning, _ts = self._data[key]
            self._data.move_to_end(key)
            return sim, verdict, reasoning

    def set(self, key: str, similarity_01: float, verdict: str, reasoning: str) -> None:
        with self._lock:
            self._data[key] = (similarity_01, verdict, reasoning, time.time())
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)


_pair_cache = _PairResultCache(settings.PLAGIARISM_LLM_ONLY_PAIR_CACHE_MAX)

_llm_only_spacing_lock = threading.Lock()
_llm_only_next_start_monotonic: float = 0.0


def _await_llm_only_pair_spacing() -> None:
    """全局限制「下一次发起 LLM 比对」的最早时刻，避免多篇并行时仍显得过快或打满 QPS。"""
    gap = float(getattr(settings, "PLAGIARISM_LLM_ONLY_MIN_INTERVAL_SECONDS", 0.0) or 0.0)
    if gap <= 0:
        return
    global _llm_only_next_start_monotonic
    with _llm_only_spacing_lock:
        now = time.monotonic()
        if now < _llm_only_next_start_monotonic:
            time.sleep(_llm_only_next_start_monotonic - now)
            now = time.monotonic()
        _llm_only_next_start_monotonic = now + gap


def _cache_key(source: str, target: str, model: str) -> str:
    raw = f"{model}|{source}|{target}"
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()


def _judge_one_pair(
    llm_client: LLMClient,
    source: str,
    target: str,
    sem: threading.BoundedSemaphore,
    model_label: str,
) -> Tuple[float, str, str, Optional[str]]:
    """
    返回 (similarity 0~1, verdict, reasoning, error_message_or_none)
    """
    ck = _cache_key(source, target, model_label)
    hit = _pair_cache.get(ck)
    if hit is not None:
        sim, verdict, reasoning = hit
        return sim, verdict, reasoning, None

    err: Optional[str] = None
    try:
        _await_llm_only_pair_spacing()
        with sem:
            judge = LLMJudge(llm_client=llm_client)
            j = judge.judge(source, target, mode="quick_screen")
        sim = float(j.similarity_score)
        verdict = str(j.verdict or "coincidence")
        reasoning = str(j.reasoning or "")
        _pair_cache.set(ck, sim, verdict, reasoning)
        return sim, verdict, reasoning, None
    except Exception as e:
        err = str(e) or "LLM调用失败"
        logger.warning("llm_only pair judge failed: %s", err)
        return 0.0, "coincidence", "", err


def run_llm_only_pipeline(
    query_text: str,
    comparison_docs: List[Dict[str, Any]],
    llm_client: LLMClient,
    *,
    llm_query_text_full: Optional[str] = None,
    llm_doc_texts_full: Optional[Dict[str, str]] = None,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    纯大模型查重：逐篇与 query 调用 LLMJudge，返回与混合模式相近的 results 结构（百分比相似度）。
    """
    if not settings.PLAGIARISM_LLM_ONLY_ENABLED:
        return [], {"mode": "llm_only", "disabled": True, "reason": "PLAGIARISM_LLM_ONLY_ENABLED=false"}

    n_candidates = len(comparison_docs)
    cap = int(getattr(settings, "PLAGIARISM_LLM_ONLY_MAX_COMPARISONS", 0) or 0)
    if cap > 0:
        max_cmp = min(n_candidates, cap)
    else:
        max_cmp = n_candidates

    cap_chars = int(settings.PLAGIARISM_LLM_ONLY_MAX_CHARS_PER_DOC)
    unlimited = cap_chars <= 0
    max_chars = None if unlimited else max(500, cap_chars)
    concurrency = max(1, min(32, int(settings.PLAGIARISM_LLM_ONLY_CONCURRENCY)))

    source_raw = (llm_query_text_full if llm_query_text_full is not None else query_text) or ""
    if unlimited:
        source_trunc, source_was_trunc = source_raw, False
    else:
        source_trunc, source_was_trunc = truncate_to_sentences(source_raw, max_chars)  # type: ignore[arg-type]

    sliced = comparison_docs[:max_cmp]
    total_pairs = len(sliced)
    if progress_callback and total_pairs > 0:
        try:
            progress_callback(0, total_pairs, f"开始大模型比对（共 {total_pairs} 篇）…")
        except Exception:
            pass
    model_label = getattr(llm_client, "model", None) or "default"
    sem = threading.BoundedSemaphore(concurrency)
    t0 = time.time()

    def task(doc: Dict[str, Any]) -> Dict[str, Any]:
        did = doc.get("doc_id")
        fname = doc.get("filename", "") or ""
        target_raw = ""
        if llm_doc_texts_full and did is not None:
            target_raw = llm_doc_texts_full.get(str(did), "") or ""
        if not target_raw:
            target_raw = doc.get("text") or ""
        if unlimited:
            target_trunc, target_was_trunc = target_raw, False
        else:
            target_trunc, target_was_trunc = truncate_to_sentences(target_raw, max_chars)  # type: ignore[arg-type]

        sim_01, verdict, reasoning, err = _judge_one_pair(
            llm_client, source_trunc, target_trunc, sem, model_label
        )
        sim_pct = round(min(100.0, max(0.0, sim_01 * 100.0)), 2)
        row: Dict[str, Any] = {
            "doc_id": did,
            "filename": fname,
            "similarity": sim_pct,
            "similar_segments": [],
            "llm_verdict": verdict,
            "llm_reasoning": reasoning or (f"调用失败：{err}" if err else ""),
        }
        if err:
            row["llm_only_error"] = err
        if source_was_trunc or target_was_trunc:
            row["llm_only_truncated"] = True
        return row

    results_map: Dict[str, Dict[str, Any]] = {}
    failures = 0
    done_count = 0
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        future_to_id = {}
        for d in sliced:
            fut = pool.submit(task, d)
            future_to_id[fut] = str(d.get("doc_id", ""))

        for fut in as_completed(future_to_id):
            try:
                row = fut.result()
                results_map[str(row.get("doc_id", ""))] = row
                if row.get("llm_only_error"):
                    failures += 1
            except Exception as e:
                failures += 1
                _id = future_to_id.get(fut, "")
                logger.warning("llm_only worker failed doc_id=%s: %s", _id, e)
            finally:
                done_count += 1
                if progress_callback and total_pairs > 0:
                    try:
                        progress_callback(
                            done_count,
                            total_pairs,
                            f"已完成 {done_count}/{total_pairs} 篇 LLM 比对",
                        )
                    except Exception:
                        pass

    ordered: List[Dict[str, Any]] = []
    for d in sliced:
        key = str(d.get("doc_id", ""))
        if key in results_map:
            ordered.append(results_map[key])
    ordered.sort(key=lambda x: float(x.get("similarity") or 0), reverse=True)

    elapsed = time.time() - t0
    meta: Dict[str, Any] = {
        "mode": "llm_only",
        "max_comparisons": max_cmp,
        "max_comparisons_env_cap": cap if cap > 0 else None,
        "compared": len(ordered),
        "total_candidates": len(comparison_docs),
        "truncated_max_chars": max_chars,
        "source_truncated": source_was_trunc,
        "concurrency": concurrency,
        "duration_seconds": round(elapsed, 3),
        "pair_cache_max": settings.PLAGIARISM_LLM_ONLY_PAIR_CACHE_MAX,
        "min_interval_seconds": float(
            getattr(settings, "PLAGIARISM_LLM_ONLY_MIN_INTERVAL_SECONDS", 0.0) or 0.0
        ),
        "failures": failures,
    }
    if cap > 0 and n_candidates > max_cmp:
        meta["capped"] = True

    return ordered, meta

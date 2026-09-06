"""
Quick Check API routes - Similarity checking and scoring without login
"""
import os
import asyncio
import uuid
import shutil
import hashlib
import re
import difflib
from pathlib import Path
import time
import json
from functools import partial
from typing import Optional, List, Dict, Any, Tuple, Set
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form, BackgroundTasks
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.database import get_db, SessionLocal
from app.models.history_document import HistoryDocument
from app.models.plagiarism_task import PlagiarismCheckTask, PlagiarismTaskStatus
from app.models.llm_config import UserLLMConfig
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.plagiarism.preprocess import DocumentParser
from app.plagiarism.exceptions import PlagiarismPreprocessError
from app.plagiarism.pipeline import run_pipeline, run_pipeline_with_meta, _split_text
from app.plagiarism.llm_only import run_llm_only_pipeline
from app.core.llm_integration.client import LLMClient
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.llm_config_owner import llm_config_owner_user_id
from app.utils.logger import get_logger
from concurrent.futures import ThreadPoolExecutor

router = APIRouter(prefix="/api/quick-check", tags=["quick-check"])
logger = get_logger("quick_check")

# 创建线程池执行器
executor = ThreadPoolExecutor(max_workers=4)

# 创建DOC转换锁，确保顺序执行避免LibreOffice冲突
doc_conversion_lock = asyncio.Lock()

# 历史文档缓存：轻量指纹失效（条数 + 正文总长度 + max id），避免 TTL 内库已变仍用旧列表
_history_docs_cache: Dict[str, Any] = {}


def _batch_attach_total_wall(payload: Dict[str, Any], t0: float) -> Dict[str, Any]:
    sec = round(time.perf_counter() - t0, 3)
    tm = payload.get("timing")
    if isinstance(tm, dict):
        tm = dict(tm)
    else:
        tm = {}
    tm["batch_request_wall_seconds"] = sec
    payload["timing"] = tm
    # 根级冗余字段：部分客户端只扫顶层，不读 result.timing
    payload["batch_request_wall_seconds"] = sec
    try:
        logger.info(
            "批量查重总耗时 batch_request_wall_seconds=%.3f batch_compare_mode=%s",
            sec,
            payload.get("batch_compare_mode") or "",
        )
    except Exception:
        pass
    return payload


def _history_library_fingerprint(db: Session) -> str:
    row = (
        db.query(
            func.count(HistoryDocument.id),
            func.coalesce(func.sum(func.length(HistoryDocument.text_content)), 0),
            func.coalesce(func.max(HistoryDocument.id), 0),
        )
        .filter(
            HistoryDocument.text_content.isnot(None),
            HistoryDocument.text_content != "",
        )
        .one()
    )
    cnt, total_chars, max_id = int(row[0]), int(row[1] or 0), int(row[2] or 0)
    return f"{cnt}:{total_chars}:{max_id}"


def get_cached_history_docs(db: Session, max_docs: Optional[int] = 100) -> List[HistoryDocument]:
    """获取缓存的历史文档，max_docs 为 None 时获取全部"""
    cache_key = f"history_docs_{max_docs if max_docs is not None else 'all'}"
    fp = _history_library_fingerprint(db)
    entry = _history_docs_cache.get(cache_key)
    if entry and entry.get("fingerprint") == fp:
        logger.debug("使用缓存的历史文档数据，包含 %s 个文档", len(entry["docs"]))
        return entry["docs"]

    logger.debug("历史文档缓存未命中或库已变化，从数据库查询")
    start_time = time.time()

    query = db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != "",
    ).order_by(HistoryDocument.created_at.desc())
    if max_docs is not None:
        query = query.limit(max_docs)
    docs = query.all()

    query_time = time.time() - start_time
    logger.debug(
        "数据库查询历史文档完成，耗时: %.3f秒，获取文档数量: %s",
        query_time,
        len(docs),
    )

    _history_docs_cache[cache_key] = {"docs": docs, "fingerprint": fp}
    return docs

def clear_history_docs_cache():
    """清除历史文档缓存（当有新文档上传时调用）"""
    global _history_docs_cache
    _history_docs_cache.clear()
    logger.debug("历史文档缓存已清除")


def parse_plagiarism_text_like_quick_check(
    file_processor: FileProcessor,
    file_content: bytes,
    filename: str,
) -> Tuple[str, Any, str]:
    """
    与单文件快检 _parse_upload 一致：.doc 先转 docx；优先「评阅人签字 + 文件名题目」裁切正文；
    失败则第 1 页起全文。供历史库入库等与快检对齐的正文来源。
    返回 (text_for_similarity, sentences_full, full_text_for_llm)。
    """
    content_to_use = file_content
    name_to_use = os.path.basename(filename)
    if name_to_use.lower().endswith(".doc"):
        try:
            docx_bytes = file_processor.doc_to_docx(file_content, name_to_use)
            content_to_use = docx_bytes
            name_to_use = (
                name_to_use[:-4] + ".docx" if name_to_use.lower().endswith(".doc") else name_to_use
            )
        except Exception:
            pass
    sentences_full = None
    text_for_similarity = ""
    full_text_for_llm = ""

    filtered_pair = _try_quick_check_template_filtered_body(
        file_processor, content_to_use, name_to_use
    )
    if filtered_pair:
        text_for_similarity, sentences_full = filtered_pair[0], filtered_pair[1]
        full_text_for_llm = filtered_pair[0]
    else:
        try:
            text_for_similarity = file_processor.parse_file_content(
                content_to_use, name_to_use, start_from_page=1
            )
        except (PlagiarismPreprocessError, Exception):
            text_for_similarity = ""

        try:
            parser = DocumentParser()
            sentences_full = parser.parse_from_bytes(
                content_to_use, name_to_use, paper_id="", start_from_page=1
            )
        except (PlagiarismPreprocessError, Exception):
            sentences_full = None

        full_text_for_llm = text_for_similarity

    return (text_for_similarity, sentences_full, full_text_for_llm)


def _try_quick_check_template_filtered_body(
    file_processor: FileProcessor,
    content_to_use: bytes,
    name_to_use: str,
) -> Optional[Tuple[str, List[Any]]]:
    """
    与自动批改一致：文件名解析 report_title + doc 元素序（段落/表格交错）提取裁切后正文。
    """
    try:
        filtered_raw = file_processor.parse_docx_content(
            content_to_use, start_from_page=1, filename=name_to_use
        )
    except Exception:
        return None
    if not filtered_raw or not filtered_raw.strip():
        return None
    parser = DocumentParser()
    sentences_full = parser._raw_to_sentences(filtered_raw, paper_id="")
    return (filtered_raw, sentences_full)


def _llm_body_text_for_history_path(
    file_processor: FileProcessor,
    file_path: Optional[str],
    fallback_text: str,
) -> str:
    if not file_path or not os.path.isfile(file_path):
        return fallback_text or ""
    try:
        with open(file_path, "rb") as f:
            content = f.read()
        name = os.path.basename(file_path)
        if name.lower().endswith(".doc"):
            try:
                content = file_processor.doc_to_docx(content, name)
                name = name[:-4] + ".docx" if name.lower().endswith(".doc") else name
            except Exception:
                return fallback_text or ""
        if not name.lower().endswith(".docx"):
            return fallback_text or ""
        got = _try_quick_check_template_filtered_body(file_processor, content, name)
        if got:
            return got[0]
    except Exception:
        pass
    return fallback_text or ""


def _build_plagiarism_llm_client(
    db: Session,
    timeout_cap: Optional[int] = None,
) -> Optional[LLMClient]:
    try:
        uid = llm_config_owner_user_id(db)
        llm_config = (
            db.query(UserLLMConfig)
            .filter(UserLLMConfig.user_id == uid, UserLLMConfig.is_active == True)
            .first()
        )
        if not llm_config:
            return None
        api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
        base_t = (
            llm_config.timeout
            if llm_config.timeout is not None
            else getattr(settings, "LLM_TIMEOUT", 60)
        )
        timeout = int(base_t)
        cap = timeout_cap
        if cap is not None and int(cap) > 0:
            timeout = min(timeout, int(cap))
        return LLMClient(
            api_key=api_key,
            api_base=llm_config.api_base,
            model=llm_config.model,
            timeout=timeout,
            max_retries=llm_config.max_retries,
            request_interval_seconds=llm_config.request_interval_seconds,
        )
    except Exception:
        return None


def _validate_quick_check_file_bytes(
    file_processor: FileProcessor,
    file_content: bytes,
    filename: str,
) -> None:
    if not filename.endswith((".doc", ".docx")):
        raise ValueError("只支持上传.doc和.docx文件")
    max_size = int(settings.MAX_FILE_SIZE)
    if len(file_content) > max_size:
        raise ValueError(f"文件大小超过限制（最大 {max_size / 1024 / 1024:.1f}MB）")
    if filename.lower().endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise ValueError(f"文件格式验证失败: {validation_error}")


def _quick_check_prepare_query_text_sync(
    file_content: bytes,
    filename: str,
) -> Tuple[FileProcessor, str, str, Any, str]:
    file_processor = FileProcessor()
    _validate_quick_check_file_bytes(file_processor, file_content, filename)
    new_text, query_sentences, new_text_full_for_llm = parse_plagiarism_text_like_quick_check(
        file_processor, file_content, filename
    )
    return file_processor, filename, new_text, query_sentences, new_text_full_for_llm


async def _quick_check_prepare_query_text(
    file: UploadFile,
) -> Tuple[FileProcessor, str, str, Any, str]:
    if not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件",
        )
    file_processor = FileProcessor()
    file_content = await file.read()
    try:
        _validate_quick_check_file_bytes(file_processor, file_content, file.filename)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )

    def _parse_upload() -> Tuple[str, Any, str]:
        return parse_plagiarism_text_like_quick_check(
            file_processor, file_content, file.filename
        )

    parse_timeout = getattr(settings, "FILE_PARSE_TIMEOUT", 30) or 30
    try:
        new_text, query_sentences, new_text_full_for_llm = await asyncio.wait_for(
            asyncio.get_event_loop().run_in_executor(executor, _parse_upload),
            timeout=parse_timeout,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=408, detail=f"文件解析超时（超过{parse_timeout}秒）"
        )
    except ValueError as e:
        error_msg = str(e)
        if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式异常，无法解析: {error_msg}",
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件解析失败: {error_msg}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件解析失败: {str(e)}",
        )
    return file_processor, file.filename, new_text, query_sentences, new_text_full_for_llm


def _unlink_plagiarism_temp(path: Optional[str]) -> None:
    if not path:
        return
    try:
        p = Path(path)
        if p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


def _json_dumps_task_result(obj: Any) -> str:
    """任务落库 JSON：兼容 numpy 标量等，避免 dumps 失败导致前端拿不到 result。"""

    def _default(o: Any) -> Any:
        if hasattr(o, "item") and callable(getattr(o, "item")):
            try:
                return o.item()
            except Exception:
                pass
        raise TypeError(f"not JSON serializable: {type(o)!r}")

    return json.dumps(obj, ensure_ascii=False, default=_default)


def _patch_plagiarism_task_row(task_id: str, **kwargs: Any) -> None:
    db = SessionLocal()
    try:
        row = db.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
        if not row:
            return
        for k, v in kwargs.items():
            setattr(row, k, v)
        db.commit()
    finally:
        db.close()


def _log_plagiarism_result_summary(where: str, pipeline_meta: Optional[Dict[str, Any]], **extra: Any) -> None:
    """查重完成后将开关、耗时、分层秒数、实际参与层等写入日志（供运维与调优）。"""
    _where_label = {
        "sync_similarity": "同步·混合查重",
        "async_similarity": "异步·混合查重",
        "sync_llm_only": "同步·纯大模型",
        "async_llm_only": "异步·纯大模型",
    }
    _layer_sec_label = {
        "fingerprint": "指纹粗筛",
        "vector_init_and_search": "向量(初始化+检索)",
        "reranker_llm_postprocess": "重排/LLM/后处理",
    }

    def _yn(v: Any) -> str:
        if v is None:
            return "—"
        return "是" if v else "否"

    try:
        pm = dict(pipeline_meta or {})
        lines: List[str] = []
        lines.append("【查重结果摘要】")
        lines.append(f"  场景: {_where_label.get(where, where)}")
        if pm.get("mode") is not None or pm.get("async") is not None:
            lines.append(
                f"  模式: mode={pm.get('mode')}  async={_yn(pm.get('async'))}"
            )

        tg = pm.get("toggles") or {}
        if tg:
            lines.append(
                f"  请求开关: 向量={_yn(tg.get('vector'))}  重排={_yn(tg.get('reranker'))}  LLM终审={_yn(tg.get('llm_judge'))}"
            )

        ul = pm.get("used_layers") or {}
        if ul:
            parts = [
                f"指纹={_yn(ul.get('fingerprint'))}",
                f"向量={_yn(ul.get('vector'))}",
                f"重排={_yn(ul.get('reranker'))}",
                f"LLM={_yn(ul.get('llm_judge'))}",
                f"文本回退={_yn(ul.get('fallback_similarity'))}",
            ]
            if ul.get("fingerprint_no_candidates"):
                parts.append("指纹无候选(走全文向量)")
            lines.append("  实际参与: " + "  ".join(parts))

        if pm.get("fallback"):
            lines.append(f"  回退: 是  原因: {pm.get('fallback_reason') or '—'}")
        if pm.get("score_calibration") is not None:
            lines.append(f"  分数校准: {_yn(pm.get('score_calibration'))}")

        t = pm.get("timing") or {}
        if t:
            lines.append("  耗时:")
            if t.get("async_wall_seconds") is not None:
                lines.append(f"    · 异步端到端: {t['async_wall_seconds']}s")
            if t.get("request_wall_seconds") is not None:
                lines.append(f"    · 请求墙钟: {t['request_wall_seconds']}s")
            if t.get("pipeline_seconds") is not None:
                lines.append(f"    · 流水线(meta 内): {t['pipeline_seconds']}s")
            ls = t.get("layers_seconds") or {}
            for k, v in ls.items():
                label = _layer_sec_label.get(k, k)
                lines.append(f"    · {label}: {v}s")

        if pm.get("duration_seconds") is not None:
            lines.append(f"  LLM-only 流水线耗时: {pm['duration_seconds']}s")
        if pm.get("wall_clock_seconds") is not None:
            lines.append(f"  墙钟总耗时: {pm['wall_clock_seconds']}s")

        if extra:
            ex_parts = []
            if extra.get("task_id"):
                ex_parts.append(f"task_id={extra['task_id']}")
            if extra.get("original_file"):
                ex_parts.append(f"文件={extra['original_file']}")
            if extra.get("total_docs_checked") is not None:
                ex_parts.append(f"比对篇数={extra['total_docs_checked']}")
            if extra.get("note"):
                ex_parts.append(f"说明={extra['note']}")
            for k, v in extra.items():
                if k in ("task_id", "original_file", "total_docs_checked", "note"):
                    continue
                ex_parts.append(f"{k}={v}")
            if ex_parts:
                lines.append("  其它: " + "  ".join(ex_parts))

        logger.info("\n".join(lines))
    except Exception:
        logger.exception("查重结果摘要日志写入失败 where=%s", where)


def _execute_plagiarism_llm_only_background(task_id: str) -> None:
    temp_path: Optional[str] = None
    try:
        task_wall_t0 = time.perf_counter()
        db = SessionLocal()
        try:
            req = db.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if not req:
                return
            temp_path = req.temp_file_path
            max_docs = req.max_docs_param
            exclude_doc_id = req.exclude_doc_id
            orig_fn = req.original_filename or "upload.docx"
            req.status = PlagiarismTaskStatus.RUNNING
            req.progress_percent = 2
            req.progress_message = "任务已开始…"
            db.commit()
        finally:
            db.close()

        if not temp_path or not os.path.isfile(temp_path):
            raise FileNotFoundError("临时上传文件不存在或已清理")

        with open(temp_path, "rb") as f:
            file_content = f.read()

        _patch_plagiarism_task_row(task_id, progress_percent=5, progress_message="解析 Word 正文…")

        try:
            fp, fname, new_text, _qs, new_full = _quick_check_prepare_query_text_sync(
                file_content, orig_fn
            )
        except ValueError as ve:
            raise RuntimeError(str(ve)) from ve

        db_hist = SessionLocal()
        try:
            history_docs = get_cached_history_docs(db_hist, max_docs)
            if not history_docs:
                payload = {
                    "original_file": fname,
                    "total_docs_checked": 0,
                    "results": [],
                    "message": "历史文档库为空，无法进行查重",
                    "pipeline_meta": {
                        "mode": "llm_only",
                        "empty_library": True,
                        "async": True,
                        "timing": {
                            "async_wall_seconds": round(time.perf_counter() - task_wall_t0, 3),
                        },
                    },
                }
                _log_plagiarism_result_summary(
                    "async_llm_only",
                    payload["pipeline_meta"],
                    task_id=task_id,
                    original_file=fname,
                    total_docs_checked=0,
                    note="empty_library",
                )
                _patch_plagiarism_task_row(
                    task_id,
                    result_json=json.dumps(payload, ensure_ascii=False),
                    status=PlagiarismTaskStatus.COMPLETED,
                    progress_percent=100,
                    progress_message="完成（历史库为空）",
                )
                return

            comparison_docs = [
                {
                    "doc_id": doc.id,
                    "filename": doc.filename,
                    "text": doc.text_content or "",
                    "file_path": doc.file_path,
                }
                for doc in history_docs
            ]
            if exclude_doc_id is not None:
                comparison_docs = [
                    d for d in comparison_docs if str(d.get("doc_id")) != str(exclude_doc_id)
                ]
            if not comparison_docs:
                payload = {
                    "original_file": fname,
                    "total_docs_checked": 0,
                    "results": [],
                    "message": "排除自身后无可比对历史文档",
                    "pipeline_meta": {
                        "mode": "llm_only",
                        "no_candidates": True,
                        "async": True,
                        "timing": {
                            "async_wall_seconds": round(time.perf_counter() - task_wall_t0, 3),
                        },
                    },
                }
                _log_plagiarism_result_summary(
                    "async_llm_only",
                    payload["pipeline_meta"],
                    task_id=task_id,
                    original_file=fname,
                    total_docs_checked=0,
                    note="no_candidates",
                )
                _patch_plagiarism_task_row(
                    task_id,
                    result_json=json.dumps(payload, ensure_ascii=False),
                    status=PlagiarismTaskStatus.COMPLETED,
                    progress_percent=100,
                    progress_message="完成（无可比对文档）",
                )
                return

            llm_doc_texts_full: Dict[str, str] = {
                str(d.get("doc_id", "")): _llm_body_text_for_history_path(
                    fp, d.get("file_path"), d.get("text") or ""
                )
                for d in comparison_docs
            }
            cap = getattr(settings, "PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS", None)
            llm_client = _build_plagiarism_llm_client(db_hist, timeout_cap=cap)
            if llm_client is None:
                raise RuntimeError("未配置可用的大模型（请启用 user_id=1 的 LLM 配置）")
        finally:
            db_hist.close()

        def on_progress(cur: int, total: int, msg: str) -> None:
            if total <= 0:
                pct = 18
            else:
                pct = 18 + int(72 * cur / total)
            pct = min(98, max(10, pct))
            _patch_plagiarism_task_row(
                task_id,
                progress_percent=pct,
                progress_current=cur,
                progress_total=total,
                progress_message=msg,
            )

        _patch_plagiarism_task_row(
            task_id, progress_percent=15, progress_message="加载比对列表，准备调用大模型…"
        )

        results, meta = run_llm_only_pipeline(
            new_text,
            comparison_docs,
            llm_client,
            llm_query_text_full=new_full,
            llm_doc_texts_full=llm_doc_texts_full,
            progress_callback=on_progress,
        )
        meta = dict(meta)
        meta["async"] = True
        tm = meta.setdefault("timing", {})
        tm["async_wall_seconds"] = round(time.perf_counter() - task_wall_t0, 3)
        if meta.get("duration_seconds") is not None:
            tm["pipeline_seconds"] = meta["duration_seconds"]
        payload = {
            "original_file": fname,
            "total_docs_checked": len(results),
            "results": results,
            "pipeline_meta": meta,
        }
        _log_plagiarism_result_summary(
            "async_llm_only",
            meta,
            task_id=task_id,
            original_file=fname,
            total_docs_checked=len(results),
        )
        _patch_plagiarism_task_row(
            task_id,
            result_json=json.dumps(payload, ensure_ascii=False),
            status=PlagiarismTaskStatus.COMPLETED,
            progress_percent=100,
            progress_message="完成",
            progress_current=len(results),
            progress_total=max(len(results), 1),
        )
    except Exception as e:
        logger.exception("plagiarism async task %s failed", task_id)
        _patch_plagiarism_task_row(
            task_id,
            status=PlagiarismTaskStatus.FAILED,
            error_message=str(e) or "任务失败",
            progress_message=(str(e) or "任务失败")[:500],
        )
    finally:
        _unlink_plagiarism_temp(temp_path)
        dbc = SessionLocal()
        try:
            row = dbc.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if row:
                row.temp_file_path = None
                dbc.commit()
        finally:
            dbc.close()


def _execute_similarity_background(
    task_id: str,
    use_vector: Optional[bool],
    use_reranker: Optional[bool],
    use_llm_judge: Optional[bool],
    use_dual_embedding: Optional[bool] = None,
) -> None:
    """
    mixed 模式的异步后台任务（粗粒度进度更新，进度来自主流程阶段，不依赖 pipeline 内部回调）。
    """
    temp_path: Optional[str] = None
    try:
        task_wall_t0 = time.perf_counter()
        db = SessionLocal()
        try:
            req = db.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if not req:
                return
            temp_path = req.temp_file_path
            max_docs = req.max_docs_param
            exclude_doc_id = req.exclude_doc_id
            orig_fn = req.original_filename or "upload.docx"

            req.status = PlagiarismTaskStatus.RUNNING
            req.progress_percent = 2
            req.progress_message = "任务已开始…"
            db.commit()
        finally:
            db.close()

        if not temp_path or not os.path.isfile(temp_path):
            raise FileNotFoundError("临时上传文件不存在或已清理")

        with open(temp_path, "rb") as f:
            file_content = f.read()

        _patch_plagiarism_task_row(task_id, progress_percent=5, progress_message="解析 Word 正文…")

        try:
            fp, fname, new_text, query_sentences, new_full = _quick_check_prepare_query_text_sync(
                file_content, orig_fn
            )
        except ValueError as ve:
            raise RuntimeError(str(ve)) from ve

        # 独立数据库会话：避免长任务期间影响请求会话
        db_hist = SessionLocal()
        try:
            _patch_plagiarism_task_row(task_id, progress_percent=15, progress_message="加载历史文档库…")
            history_docs = get_cached_history_docs(db_hist, max_docs)
            if not history_docs:
                payload = {
                    "original_file": fname,
                    "total_docs_checked": 0,
                    "results": [],
                    "message": "历史文档库为空，无法进行查重",
                    "pipeline_meta": {
                        "mode": "mixed",
                        "empty_library": True,
                        "async": True,
                        "timing": {
                            "async_wall_seconds": round(time.perf_counter() - task_wall_t0, 3),
                        },
                    },
                }
                _log_plagiarism_result_summary(
                    "async_similarity",
                    payload["pipeline_meta"],
                    task_id=task_id,
                    original_file=fname,
                    total_docs_checked=0,
                    note="empty_library",
                )
                _patch_plagiarism_task_row(
                    task_id,
                    result_json=json.dumps(payload, ensure_ascii=False),
                    status=PlagiarismTaskStatus.COMPLETED,
                    progress_percent=100,
                    progress_message="完成（历史库为空）",
                )
                return

            comparison_docs = [
                {
                    "doc_id": doc.id,
                    "filename": doc.filename,
                    "text": doc.text_content or "",
                    "file_path": doc.file_path,
                }
                for doc in history_docs
            ]
            if exclude_doc_id is not None:
                comparison_docs = [
                    d for d in comparison_docs if str(d.get("doc_id")) != str(exclude_doc_id)
                ]
            if not comparison_docs:
                payload = {
                    "original_file": fname,
                    "total_docs_checked": 0,
                    "results": [],
                    "message": "排除自身后无可比对历史文档",
                    "pipeline_meta": {
                        "mode": "mixed",
                        "no_candidates": True,
                        "async": True,
                        "timing": {
                            "async_wall_seconds": round(time.perf_counter() - task_wall_t0, 3),
                        },
                    },
                }
                _log_plagiarism_result_summary(
                    "async_similarity",
                    payload["pipeline_meta"],
                    task_id=task_id,
                    original_file=fname,
                    total_docs_checked=0,
                    note="no_candidates",
                )
                _patch_plagiarism_task_row(
                    task_id,
                    result_json=json.dumps(payload, ensure_ascii=False),
                    status=PlagiarismTaskStatus.COMPLETED,
                    progress_percent=100,
                    progress_message="完成（无可比对文档）",
                )
                return

            _patch_plagiarism_task_row(task_id, progress_percent=30, progress_message="准备比对文档与上下文…")

            similarity_service = SimilarityService(db_hist)
            llm_doc_texts_full: Dict[str, str] = {
                str(d.get("doc_id", "")): _llm_body_text_for_history_path(
                    fp, d.get("file_path"), d.get("text") or ""
                )
                for d in comparison_docs
            }

            _patch_plagiarism_task_row(task_id, progress_percent=55, progress_message="构建多层查重流水线…")

            llm_client_for_plagiarism = _build_plagiarism_llm_client(db_hist)

            _patch_plagiarism_task_row(task_id, progress_percent=70, progress_message="开始比对（多层流水线）…")

            results, pipeline_meta = run_pipeline_with_meta(
                new_text,
                comparison_docs,
                similarity_service,
                query_sentences=query_sentences,
                llm_client=llm_client_for_plagiarism,
                llm_query_text_full=new_full,
                llm_doc_texts_full=llm_doc_texts_full,
                use_vector=use_vector,
                use_reranker=use_reranker,
                use_llm_judge=use_llm_judge,
                use_dual_embedding=use_dual_embedding,
            )
        finally:
            db_hist.close()

        meta = dict(pipeline_meta or {})
        meta["mode"] = "mixed"
        meta["async"] = True
        tm = meta.setdefault("timing", {})
        tm["async_wall_seconds"] = round(time.perf_counter() - task_wall_t0, 3)

        payload = {
            "original_file": fname,
            "total_docs_checked": len(results),
            "results": results,
            "pipeline_meta": meta,
        }

        _log_plagiarism_result_summary(
            "async_similarity",
            meta,
            task_id=task_id,
            original_file=fname,
            total_docs_checked=len(results),
        )
        _patch_plagiarism_task_row(
            task_id,
            result_json=json.dumps(payload, ensure_ascii=False),
            status=PlagiarismTaskStatus.COMPLETED,
            progress_percent=100,
            progress_message="完成",
            progress_current=len(results),
            progress_total=max(len(results), 1),
        )
    except Exception as e:
        logger.exception("similarity mixed async task %s failed", task_id)
        _patch_plagiarism_task_row(
            task_id,
            status=PlagiarismTaskStatus.FAILED,
            error_message=str(e) or "任务失败",
            progress_message=(str(e) or "任务失败")[:500],
        )
    finally:
        _unlink_plagiarism_temp(temp_path)
        dbc = SessionLocal()
        try:
            row = dbc.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if row:
                row.temp_file_path = None
                dbc.commit()
        finally:
            dbc.close()


@router.post("/similarity")
async def quick_check_similarity(
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    use_vector: Optional[bool] = Form(None),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
    use_dual_embedding: Optional[bool] = Form(None),
    db: Session = Depends(get_db)
):
    """快速查重：与历史文档库对比，max_docs 为 None 时与全部历史文档对比"""
    total_start_time = time.time()
    file_processor, _, new_text, query_sentences, new_text_full_for_llm = (
        await _quick_check_prepare_query_text(file)
    )
    
    # 获取历史文档，max_docs 为 None 时获取全部
    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比文档数量需在 1-10000 之间"
        )
    history_docs = get_cached_history_docs(db, max_docs)
    
    if not history_docs:
        return {
            "original_file": file.filename,
            "total_docs_checked": 0,
            "results": [],
            "message": "历史文档库为空，无法进行查重"
        }
    
    similarity_service = SimilarityService(db)
    comparison_docs = [
        {"doc_id": doc.id, "filename": doc.filename, "text": doc.text_content or "", "file_path": doc.file_path}
        for doc in history_docs
    ]
    if exclude_doc_id is not None:
        comparison_docs = [d for d in comparison_docs if str(d.get("doc_id")) != str(exclude_doc_id)]
    if not comparison_docs:
        return {
            "original_file": file.filename,
            "total_docs_checked": 0,
            "results": [],
            "message": "排除自身后无可比对历史文档"
        }
    try:
        logger.info(
            "查重开关(单文件): use_vector=%s, use_reranker=%s, use_llm_judge=%s, use_dual_embedding=%s",
            use_vector,
            use_reranker,
            use_llm_judge,
            use_dual_embedding,
        )
    except Exception:
        pass

    llm_doc_texts_full: Dict[str, str] = {
        str(d.get("doc_id", "")): _llm_body_text_for_history_path(
            file_processor, d.get("file_path"), d.get("text") or ""
        )
        for d in comparison_docs
    }

    llm_client_for_plagiarism = _build_plagiarism_llm_client(db)

    loop = asyncio.get_event_loop()

    def _run_pipeline():
        return run_pipeline_with_meta(
            new_text,
            comparison_docs,
            similarity_service,
            query_sentences=query_sentences,
            llm_client=llm_client_for_plagiarism,
            llm_query_text_full=new_text_full_for_llm,
            llm_doc_texts_full=llm_doc_texts_full,
            use_vector=use_vector,
            use_reranker=use_reranker,
            use_llm_judge=use_llm_judge,
            use_dual_embedding=use_dual_embedding,
        )

    results, pipeline_meta = await loop.run_in_executor(executor, _run_pipeline)

    # 性能监控：记录总耗时
    total_time = time.time() - total_start_time
    # 查重结果日志（便于排查与调优）
    try:
        top_n = min(3, len(results))
        top_slice = results[:top_n]
        logger.info(
            "快速查重完成 - 文件: %s, 对比文档数: %s, 前 %s 个相似结果: %s",
            file.filename,
            len(results),
            top_n,
            [
                {
                    "doc_id": r.get("doc_id"),
                    "filename": r.get("filename"),
                    "similarity": r.get("similarity"),
                }
                for r in top_slice
            ],
        )
        for r in top_slice:
            segments = r.get("similar_segments") or []
            logger.info(
                "对比片段 - doc_id=%s, filename=%s, segments=%s",
                r.get("doc_id"),
                r.get("filename"),
                len(segments),
            )
            for idx, seg in enumerate(segments[:3], start=1):
                text1 = str(seg.get("text1_segment", ""))
                text2 = str(seg.get("text2_segment", ""))
                logger.info(
                    "片段#%s 相似度=%.2f%%\ntext1=%s\ntext2=%s",
                    idx,
                    float(seg.get("similarity", 0)),
                    text1[:300] + ("..." if len(text1) > 300 else ""),
                    text2[:300] + ("..." if len(text2) > 300 else ""),
                )
    except Exception:
        # 日志本身不影响主流程
        pass
    logger.info(
        f"查重完成 - 文件: {file.filename}, "
        f"检查文档数: {len(results)}, "
        f"总耗时: {total_time:.3f}秒, "
        f"平均每文档耗时: {total_time/max(len(results), 1):.3f}秒"
    )

    if isinstance(pipeline_meta, dict):
        tm = pipeline_meta.setdefault("timing", {})
        tm["request_wall_seconds"] = round(time.time() - total_start_time, 3)

    _log_plagiarism_result_summary(
        "sync_similarity",
        pipeline_meta if isinstance(pipeline_meta, dict) else None,
        original_file=file.filename,
        total_docs_checked=len(results),
    )

    return {
        "original_file": file.filename,
        "total_docs_checked": len(results),
        "results": results,
        "pipeline_meta": pipeline_meta,
    }


@router.post("/similarity/async")
async def quick_check_similarity_async(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    use_vector: Optional[bool] = Form(None),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
    use_dual_embedding: Optional[bool] = Form(None),
    db: Session = Depends(get_db),
):
    """
    mixed 模式异步任务：返回 task_id 后，客户端轮询 GET /api/quick-check/task/{task_id} 获取进度与结果。
    """
    if not file.filename or not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件",
        )

    file_content = await file.read()
    fp0 = FileProcessor()
    try:
        _validate_quick_check_file_bytes(fp0, file_content, file.filename)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比文档数量需在 1-10000 之间",
        )

    task_id = str(uuid.uuid4())
    store_dir = Path(settings.UPLOAD_DIR) / "plagiarism_async"
    store_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(file.filename).suffix
    if ext.lower() not in (".doc", ".docx"):
        ext = ".docx"
    dest = store_dir / f"{task_id}{ext}"
    dest.write_bytes(file_content)

    row = PlagiarismCheckTask(
        id=task_id,
        mode="mixed",
        status=PlagiarismTaskStatus.PENDING,
        progress_percent=0,
        progress_message="排队中…",
        temp_file_path=str(dest.resolve()),
        original_filename=file.filename,
        max_docs_param=max_docs,
        exclude_doc_id=exclude_doc_id,
    )
    db.add(row)
    db.commit()

    background_tasks.add_task(
        _execute_similarity_background,
        task_id,
        use_vector,
        use_reranker,
        use_llm_judge,
        use_dual_embedding,
    )

    return {
        "task_id": task_id,
        "status": "pending",
        "poll_url": f"/api/quick-check/task/{task_id}",
    }


@router.post("/similarity-llm-only")
async def quick_check_similarity_llm_only(
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """
    快速查重（纯大模型路径）：仅调用 LLM 逐篇对比，不经过指纹/向量/重排。
    受 PLAGIARISM_LLM_ONLY_* 配置约束（篇数上限、单侧正文上限 0=全文、并发等）。
    """
    if not getattr(settings, "PLAGIARISM_LLM_ONLY_ENABLED", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="纯大模型查重已在服务端关闭（PLAGIARISM_LLM_ONLY_ENABLED=false）",
        )
    total_start_time = time.time()
    file_processor, fname, new_text, _query_sentences, new_text_full_for_llm = (
        await _quick_check_prepare_query_text(file)
    )

    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比文档数量需在 1-10000 之间",
        )
    history_docs = get_cached_history_docs(db, max_docs)
    if not history_docs:
        return {
            "original_file": fname,
            "total_docs_checked": 0,
            "results": [],
            "message": "历史文档库为空，无法进行查重",
            "pipeline_meta": {"mode": "llm_only", "empty_library": True},
        }

    comparison_docs = [
        {
            "doc_id": doc.id,
            "filename": doc.filename,
            "text": doc.text_content or "",
            "file_path": doc.file_path,
        }
        for doc in history_docs
    ]
    if exclude_doc_id is not None:
        comparison_docs = [
            d for d in comparison_docs if str(d.get("doc_id")) != str(exclude_doc_id)
        ]
    if not comparison_docs:
        return {
            "original_file": fname,
            "total_docs_checked": 0,
            "results": [],
            "message": "排除自身后无可比对历史文档",
            "pipeline_meta": {"mode": "llm_only", "no_candidates": True},
        }

    llm_doc_texts_full: Dict[str, str] = {
        str(d.get("doc_id", "")): _llm_body_text_for_history_path(
            file_processor, d.get("file_path"), d.get("text") or ""
        )
        for d in comparison_docs
    }

    cap = getattr(settings, "PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS", None)
    llm_client = _build_plagiarism_llm_client(db, timeout_cap=cap)
    if llm_client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置可用的大模型（请在系统中启用 user_id=1 的 LLM 配置）",
        )

    try:
        logger.info(
            "纯大模型查重: max_docs=%s, exclude=%s, candidates=%s, env_max_comparisons=%s(0=不截断)",
            max_docs,
            exclude_doc_id,
            len(comparison_docs),
            getattr(settings, "PLAGIARISM_LLM_ONLY_MAX_COMPARISONS", 0),
        )
    except Exception:
        pass

    loop = asyncio.get_event_loop()

    def _run():
        return run_llm_only_pipeline(
            new_text,
            comparison_docs,
            llm_client,
            llm_query_text_full=new_text_full_for_llm,
            llm_doc_texts_full=llm_doc_texts_full,
        )

    results, pipeline_meta = await loop.run_in_executor(executor, _run)
    total_time = time.time() - total_start_time
    pipeline_meta["wall_clock_seconds"] = round(total_time, 3)
    tm = pipeline_meta.setdefault("timing", {})
    tm["request_wall_seconds"] = round(total_time, 3)
    if pipeline_meta.get("duration_seconds") is not None:
        tm["pipeline_seconds"] = pipeline_meta["duration_seconds"]
    _log_plagiarism_result_summary(
        "sync_llm_only",
        pipeline_meta,
        original_file=fname,
        total_docs_checked=len(results),
    )
    logger.info(
        "纯大模型查重完成 - 文件: %s, 返回条数: %s, 耗时: %.3fs",
        fname,
        len(results),
        total_time,
    )
    return {
        "original_file": fname,
        "total_docs_checked": len(results),
        "results": results,
        "pipeline_meta": pipeline_meta,
    }


@router.post("/similarity-llm-only/async")
async def quick_check_similarity_llm_only_async(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """
    提交纯大模型查重异步任务：立即返回 task_id，客户端轮询 GET /api/quick-check/task/{task_id}。
    上传文件暂存磁盘，任务结束后删除。
    """
    if not getattr(settings, "PLAGIARISM_LLM_ONLY_ENABLED", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="纯大模型查重已在服务端关闭（PLAGIARISM_LLM_ONLY_ENABLED=false）",
        )
    if not file.filename or not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件",
        )

    file_content = await file.read()
    fp0 = FileProcessor()
    try:
        _validate_quick_check_file_bytes(fp0, file_content, file.filename)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="对比文档数量需在 1-10000 之间",
        )

    cap = getattr(settings, "PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS", None)
    if _build_plagiarism_llm_client(db, timeout_cap=cap) is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置可用的大模型（请在系统中启用 user_id=1 的 LLM 配置）",
        )

    task_id = str(uuid.uuid4())
    store_dir = Path(settings.UPLOAD_DIR) / "plagiarism_async"
    store_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename).suffix
    if ext.lower() not in (".doc", ".docx"):
        ext = ".docx"
    dest = store_dir / f"{task_id}{ext}"
    dest.write_bytes(file_content)

    row = PlagiarismCheckTask(
        id=task_id,
        mode="llm_only",
        status=PlagiarismTaskStatus.PENDING,
        progress_percent=0,
        progress_message="排队中…",
        temp_file_path=str(dest.resolve()),
        original_filename=file.filename,
        max_docs_param=max_docs,
        exclude_doc_id=exclude_doc_id,
    )
    db.add(row)
    db.commit()

    background_tasks.add_task(_execute_plagiarism_llm_only_background, task_id)
    return {
        "task_id": task_id,
        "status": "pending",
        "poll_url": f"/api/quick-check/task/{task_id}",
    }


@router.get("/task/{task_id}")
async def get_plagiarism_check_task(task_id: str, db: Session = Depends(get_db)):
    row = db.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    raw_st = row.status
    if isinstance(raw_st, PlagiarismTaskStatus):
        status_str = str(raw_st.value).strip().lower()
    else:
        status_str = str(raw_st).strip().lower()
    out: Dict[str, Any] = {
        "task_id": row.id,
        "mode": row.mode,
        "status": status_str,
        "progress_percent": row.progress_percent or 0,
        "progress_current": row.progress_current,
        "progress_total": row.progress_total,
        "progress_message": row.progress_message,
        "error": row.error_message,
        "result": None,
    }
    if status_str == "completed" and row.result_json:
        try:
            parsed = json.loads(row.result_json)
            out["result"] = parsed
            if isinstance(parsed, dict):
                tm = parsed.get("timing")
                if isinstance(tm, dict):
                    out["timing"] = dict(tm)
                bw = parsed.get("batch_request_wall_seconds")
                if isinstance(bw, (int, float)):
                    ttop = out.setdefault("timing", {})
                    ttop.setdefault("batch_request_wall_seconds", float(bw))
        except json.JSONDecodeError:
            out["result"] = None
    return out


def _batch_sim_text_pair(text: str, other_text: str) -> Tuple[str, str]:
    if not bool(getattr(settings, "PLAGIARISM_BATCH_LEXICAL_JIEBA", True)):
        return text, other_text
    from app.plagiarism.fingerprint.index import text_for_word_level_similarity

    return text_for_word_level_similarity(text), text_for_word_level_similarity(other_text)


def _batch_body_content_key(body: str) -> str:
    """规范化正文后取哈希，用于判断批量互查中是否「实质同一篇」（与用户感知的百分百一致更接近）。"""
    n = " ".join((body or "").split())
    return hashlib.sha256(n.encode("utf-8")).hexdigest()


def _batch_pair_effectively_identical(
    text_a: str,
    text_b: str,
    similarity_service: SimilarityService,
) -> bool:
    """严阈值直接并簇；介于松/严之间时用去空白与标点后的串相等或截断 difflib 比。"""
    strict = float(getattr(settings, "PLAGIARISM_BATCH_DUPLICATE_CLUSTER_MIN_SIM", 0.985) or 0.985)
    loose = float(getattr(settings, "PLAGIARISM_BATCH_DUPLICATE_LOOSE_SIM", 0.97) or 0.97)
    ratio_min = float(getattr(settings, "PLAGIARISM_BATCH_DUPLICATE_NORM_RATIO_MIN", 0.99) or 0.99)
    ratio_cap = int(getattr(settings, "PLAGIARISM_BATCH_DUPLICATE_NORM_RATIO_MAX_CHARS", 12000) or 12000)
    try:
        sim01 = float(similarity_service.calculate_similarity(text_a, text_b))
    except Exception:
        return False
    if sim01 + 1e-9 >= strict:
        return True
    if sim01 + 1e-9 < loose:
        return False
    try:
        norm1 = re.sub(r"[\s\W]+", "", text_a or "", flags=re.UNICODE)
        norm2 = re.sub(r"[\s\W]+", "", text_b or "", flags=re.UNICODE)
    except Exception:
        return False
    if norm1 == norm2:
        return True
    n1 = norm1[:ratio_cap]
    n2 = norm2[:ratio_cap]
    if not n1 and not n2:
        return True
    return difflib.SequenceMatcher(None, n1, n2).ratio() >= ratio_min


def _batch_cluster_near_duplicate_keys(
    file_texts: Dict[str, str],
    similarity_service: SimilarityService,
    base_keys: Dict[str, str],
) -> Dict[str, str]:
    """将批量内近重复文档合并为同一 content key，便于互查结果与第三篇一致。"""
    names = list(file_texts.keys())
    parent: Dict[str, str] = {n: n for n in names}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        pa, pb = find(a), find(b)
        if pa != pb:
            parent[pb] = pa

    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a, b = names[i], names[j]
            if base_keys[a] == base_keys[b]:
                union(a, b)
                continue
            if _batch_pair_effectively_identical(file_texts[a], file_texts[b], similarity_service):
                union(a, b)

    clusters: Dict[str, List[str]] = {}
    for n in names:
        r = find(n)
        clusters.setdefault(r, []).append(n)

    merged: Dict[str, str] = {}
    for members in clusters.values():
        cid = hashlib.sha256("|".join(sorted(members)).encode("utf-8")).hexdigest()
        ckey = f"batch_cluster:{cid}"
        for m in members:
            merged[m] = ckey
    return merged


def _swap_similar_segments_for_batch(segments: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    if not segments:
        return []
    out: List[Dict[str, Any]] = []
    for s in segments:
        if not isinstance(s, dict):
            continue
        d = dict(s)
        t1 = d.get("text1_segment")
        t2 = d.get("text2_segment")
        d["text1_segment"] = t2
        d["text2_segment"] = t1
        out.append(d)
    return out


def _sync_pipeline_vs_history_one(
    text: str,
    comparison_docs: List[Dict[str, Any]],
    similarity_service: SimilarityService,
    query_sentences: Any,
    llm_client: Optional[LLMClient],
    llm_query_text_full: str,
    llm_doc_texts_full: Dict[str, str],
    *,
    is_llm_only: bool,
    eff_use_vector: bool,
    use_reranker: Optional[bool],
    use_llm_judge: Optional[bool],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    if is_llm_only:
        if llm_client is None:
            raise ValueError("未配置可用的大模型，无法使用纯大模型与历史库比对")
        return run_llm_only_pipeline(
            text,
            comparison_docs,
            llm_client,
            llm_query_text_full=llm_query_text_full,
            llm_doc_texts_full=llm_doc_texts_full,
        )
    return run_pipeline_with_meta(
        text,
        comparison_docs,
        similarity_service,
        query_sentences=query_sentences,
        llm_client=llm_client,
        llm_query_text_full=llm_query_text_full,
        llm_doc_texts_full=llm_doc_texts_full,
        use_vector=eff_use_vector,
        use_reranker=use_reranker,
        use_llm_judge=use_llm_judge,
    )


async def _similarity_batch_vs_history_body(
    *,
    file_texts: Dict[str, str],
    file_parse_info: Dict[str, Tuple[str, Any, str]],
    failed_files: List[Dict[str, Any]],
    named_inputs: List[Tuple[str, bytes]],
    db: Session,
    file_processor: FileProcessor,
    similarity_service: SimilarityService,
    max_docs: Optional[int],
    exclude_doc_id: Optional[int],
    check_mode: str,
    use_vector: Optional[bool],
    use_reranker: Optional[bool],
    use_llm_judge: Optional[bool],
    external_progress: Optional[Any],
) -> Dict[str, Any]:
    """多文件上传：每一篇分别与历史文档库比对（与单文件 /similarity 相同流水线，非两两互查）。"""
    mode_norm = (check_mode or "mixed").strip().lower()
    is_llm_only = mode_norm == "llm_only"
    if max_docs is not None and (max_docs < 1 or max_docs > 10000):
        raise ValueError("对比文档数量需在 1-10000 之间")

    progress_callback = similarity_service.progress_callback

    def _pc(p: int, m: str):
        if progress_callback:
            try:
                progress_callback(p, m)
            except Exception:
                pass
        if external_progress is not None:
            try:
                external_progress(p, m)
            except Exception:
                pass

    _pc(22, "加载历史文档库…")
    history_docs = get_cached_history_docs(db, max_docs)
    if not history_docs:
        formatted: Dict[str, Any] = {}
        for fn in file_texts:
            formatted[fn] = {
                "original_file": fn,
                "total_docs_checked": 0,
                "results": [],
                "message": "历史文档库为空，无法进行查重",
            }
        return {
            "results": formatted,
            "failed_files": failed_files,
            "summary": {
                "total_files": len(named_inputs),
                "successful_files": len(formatted),
                "failed_files_count": len(failed_files),
            },
            "batch_compare_mode": "vs_history",
        }

    comparison_docs: List[Dict[str, Any]] = [
        {
            "doc_id": doc.id,
            "filename": doc.filename,
            "text": doc.text_content or "",
            "file_path": doc.file_path,
        }
        for doc in history_docs
    ]
    if exclude_doc_id is not None:
        comparison_docs = [d for d in comparison_docs if str(d.get("doc_id")) != str(exclude_doc_id)]
    if not comparison_docs:
        formatted = {}
        for fn in file_texts:
            formatted[fn] = {
                "original_file": fn,
                "total_docs_checked": 0,
                "results": [],
                "message": "排除自身后无可比对历史文档",
            }
        return {
            "results": formatted,
            "failed_files": failed_files,
            "summary": {
                "total_files": len(named_inputs),
                "successful_files": len(formatted),
                "failed_files_count": len(failed_files),
            },
            "batch_compare_mode": "vs_history",
        }

    llm_doc_texts_full: Dict[str, str] = {
        str(d.get("doc_id", "")): _llm_body_text_for_history_path(
            file_processor, d.get("file_path"), d.get("text") or ""
        )
        for d in comparison_docs
    }

    llm_cap = getattr(settings, "PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS", None) if is_llm_only else None
    llm_client = _build_plagiarism_llm_client(db, timeout_cap=llm_cap)
    if is_llm_only and llm_client is None:
        raise ValueError("未配置可用的大模型，无法使用纯大模型与历史库比对")

    eff_use_vector = settings.PLAGIARISM_USE_VECTOR if use_vector is None else bool(use_vector)
    loop = asyncio.get_event_loop()
    file_list = list(file_texts.items())
    n_files = len(file_list)
    formatted_results: Dict[str, Any] = {}

    for i, (fn, _text) in enumerate(file_list):
        pct = 25 + int((70 * i) / max(n_files, 1))
        _pc(min(94, pct), f"与历史库比对 {i + 1}/{n_files}: {fn}")
        _qs, _full = file_parse_info[fn][1], file_parse_info[fn][2]
        body_text = file_texts[fn]
        fn_run = partial(
            _sync_pipeline_vs_history_one,
            body_text,
            comparison_docs,
            similarity_service,
            _qs,
            llm_client,
            _full,
            llm_doc_texts_full,
            is_llm_only=is_llm_only,
            eff_use_vector=eff_use_vector,
            use_reranker=use_reranker,
            use_llm_judge=use_llm_judge,
        )
        results, pipeline_meta = await loop.run_in_executor(executor, fn_run)
        for row in results or []:
            if isinstance(row, dict):
                row.setdefault("source", "history")
        formatted_results[fn] = {
            "original_file": fn,
            "total_docs_checked": len(results or []),
            "results": list(results or []),
            "pipeline_meta": pipeline_meta if isinstance(pipeline_meta, dict) else {},
        }

    _pc(100, "查重完成（逐篇对历史库）")
    return {
        "results": formatted_results,
        "failed_files": failed_files,
        "summary": {
            "total_files": len(named_inputs),
            "successful_files": len(formatted_results),
            "failed_files_count": len(failed_files),
        },
        "batch_compare_mode": "vs_history",
    }


async def _similarity_batch_core(
    named_inputs: List[Tuple[str, bytes]],
    db: Session,
    use_reranker: Optional[bool],
    use_llm_judge: Optional[bool],
    external_progress: Optional[Any] = None,
    *,
    check_mode: str = "mixed",
    use_vector: Optional[bool] = None,
    batch_compare_mode: str = "mutual",
    max_docs: Optional[int] = None,
    exclude_doc_id: Optional[int] = None,
) -> Dict[str, Any]:
    """批量查重：mutual=本批两两互查；vs_history=每篇分别与历史库比对。check_mode: mixed | llm_only。"""
    _batch_wall_t0 = time.perf_counter()
    file_processor = FileProcessor()
    similarity_service = SimilarityService(db)
    mode_norm = (check_mode or "mixed").strip().lower()
    is_llm_only = mode_norm == "llm_only"

    progress_data = {"progress": 0, "message": "开始批量查重...", "status": "running"}

    file_texts: Dict[str, str] = {}
    file_parse_info: Dict[str, Tuple[str, Any, str]] = {}
    failed_files: List[Dict[str, Any]] = []
    total_files = len(named_inputs)

    def progress_callback(progress: int, message: str):
        nonlocal progress_data
        progress_data["progress"] = progress
        progress_data["message"] = message
        if external_progress is not None:
            try:
                external_progress(progress, message)
            except Exception:
                pass

    similarity_service.progress_callback = progress_callback

    for idx, (safe_filename, file_content) in enumerate(named_inputs):
        parse_progress = int((idx / total_files) * 20) if total_files else 0
        progress_callback(parse_progress, f"解析文件 {idx+1}/{total_files}: {safe_filename}")
        if not safe_filename:
            continue

        if safe_filename.startswith("~$"):
            logger.debug(f"跳过Office临时文件: {safe_filename}")
            failed_files.append({"filename": safe_filename, "reason": "Office临时文件(~$)，已跳过"})
            continue

        if not safe_filename.endswith((".doc", ".docx")):
            logger.debug(f"跳过文件 {safe_filename}（不是Word文档）")
            failed_files.append({"filename": safe_filename, "reason": "不是Word文档格式"})
            continue

        try:
            logger.debug(f"正在处理文件 {idx+1}/{total_files}: {safe_filename}")
            file_size = len(file_content)
            logger.debug(f"文件 {safe_filename} 大小: {file_size / 1024 / 1024:.2f} MB")

            max_size = int(settings.MAX_FILE_SIZE)
            if file_size > max_size:
                logger.warning(f"文件 {safe_filename} 超过大小限制，跳过")
                failed_files.append({
                    "filename": safe_filename,
                    "reason": f"文件大小超过限制（最大 {max_size / 1024 / 1024:.1f}MB）",
                })
                continue

            if file_size == 0:
                logger.warning(f"文件 {safe_filename} 为空，跳过")
                failed_files.append({"filename": safe_filename, "reason": "文件为空"})
                continue

            try:
                loop = asyncio.get_event_loop()

                def _parse_one():
                    return parse_plagiarism_text_like_quick_check(
                        file_processor, file_content, safe_filename
                    )

                if safe_filename.lower().endswith(".docx"):
                    is_valid, validation_error = file_processor.validate_docx_content(file_content)
                    if not is_valid:
                        logger.warning(f"文件 {safe_filename} 验证失败: {validation_error}，跳过")
                        failed_files.append({"filename": safe_filename, "reason": f"文件格式验证失败: {validation_error}"})
                        continue

                    text_for_similarity, query_sentences, full_for_llm = await loop.run_in_executor(
                        executor, _parse_one
                    )
                elif safe_filename.lower().endswith(".doc"):
                    async with doc_conversion_lock:
                        text_for_similarity, query_sentences, full_for_llm = await loop.run_in_executor(
                            executor, _parse_one
                        )
                else:
                    continue

                if text_for_similarity and text_for_similarity.strip():
                    file_texts[safe_filename] = text_for_similarity
                    file_parse_info[safe_filename] = (text_for_similarity, query_sentences, full_for_llm)
                    logger.debug(f"文件 {safe_filename} 解析成功，文本长度: {len(text_for_similarity)}")
                else:
                    logger.warning(f"文件 {safe_filename} 解析后内容为空，跳过")
                    failed_files.append({"filename": safe_filename, "reason": "解析后内容为空"})
            except ValueError as parse_error:
                error_msg = str(parse_error)
                if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
                    logger.warning(f"文件 {safe_filename} 格式异常: {error_msg}，跳过")
                    failed_files.append({"filename": safe_filename, "reason": f"文件格式异常: {error_msg}"})
                elif "LibreOffice" in error_msg or "DOC文件处理失败" in error_msg:
                    logger.warning(f"文件 {safe_filename} 转换失败: {error_msg}，跳过")
                    failed_files.append({"filename": safe_filename, "reason": f"DOC文件转换失败: 请安装LibreOffice或转换为DOCX格式"})
                else:
                    logger.error(
                        f"解析文件内容失败: {safe_filename} - {error_msg}"
                    )
                    failed_files.append({"filename": safe_filename, "reason": f"解析失败: {error_msg}"})
                continue
            except Exception:
                logger.error(
                    f"解析文件内容失败: {safe_filename}",
                    exc_info=True
                )
                continue

        except Exception as e:
            logger.error(
                f"处理文件失败: {safe_filename}",
                exc_info=True
            )
            failed_files.append({"filename": safe_filename, "reason": f"处理失败: {str(e)}"})
            continue

    if not file_texts:
        raise ValueError("没有成功解析的文件")

    bcm = (batch_compare_mode or "mutual").strip().lower()
    if bcm in ("vs_history", "history", "vs_library"):
        logger.info(
            "成功解析 %s 个文件，批量模式=逐篇对历史库（非两两互查）",
            len(file_texts),
        )
        out = await _similarity_batch_vs_history_body(
            file_texts=file_texts,
            file_parse_info=file_parse_info,
            failed_files=failed_files,
            named_inputs=named_inputs,
            db=db,
            file_processor=file_processor,
            similarity_service=similarity_service,
            max_docs=max_docs,
            exclude_doc_id=exclude_doc_id,
            check_mode=check_mode,
            use_vector=use_vector,
            use_reranker=use_reranker,
            use_llm_judge=use_llm_judge,
            external_progress=external_progress,
        )
        return _batch_attach_total_wall(out, _batch_wall_t0)

    logger.info(f"成功解析 {len(file_texts)} 个文件，开始进行相似度比较...")
    progress_callback(
        20,
        f"解析完成（{len(file_texts)} 个文件），预计算向量与索引…",
    )

    all_results = {filename: [] for filename in file_texts.keys()}
    total_comparisons = len(file_texts) * (len(file_texts) - 1) // 2
    current_comparison = 0
    file_list = list(file_texts.items())

    llm_cap = getattr(settings, "PLAGIARISM_LLM_ONLY_TIMEOUT_SECONDS", None) if is_llm_only else None
    llm_client_for_plagiarism = _build_plagiarism_llm_client(db, timeout_cap=llm_cap)
    if is_llm_only and llm_client_for_plagiarism is None:
        raise ValueError("未配置可用的大模型，无法使用纯大模型批量互查")

    eff_use_vector = settings.PLAGIARISM_USE_VECTOR if use_vector is None else bool(use_vector)

    batch_pairwise_embed_cache: Optional[Dict[str, Tuple[List[str], Any]]] = None
    if (
        not is_llm_only
        and eff_use_vector
        and bool(getattr(settings, "PLAGIARISM_USE_RERANKER", True))
        and bool(getattr(settings, "PLAGIARISM_PAIRWISE_IN_MEMORY_EMBEDDING", True))
    ):
        try:
            from app.plagiarism.embedding import EmbeddingService

            vchunk = int(getattr(settings, "PLAGIARISM_VECTOR_QUERY_CHUNK_MAX_CHARS", 1500) or 1500)
            enc_cap = 8000
            emb_batch = EmbeddingService()
            cache: Dict[str, Tuple[List[str], Any]] = {}
            embed_keys = list(file_texts.keys())
            n_emb = len(embed_keys)
            progress_callback(22, "BGE 编码批量切块（可能较慢）…")
            for ei, fn in enumerate(embed_keys):
                txt = file_texts[fn]
                chunks = _split_text(txt or "", max_chars=vchunk)
                if not chunks:
                    if (txt or "").strip():
                        chunks = [(txt or "")[:10000]]
                    else:
                        continue
                vecs = emb_batch.encode([c[:enc_cap] for c in chunks])
                cache[fn] = (chunks, vecs)
                if n_emb > 0:
                    ep = 22 + int((9 * (ei + 1)) / n_emb)
                    progress_callback(min(31, ep), f"向量化 {ei + 1}/{n_emb}: {fn}")
            if cache:
                batch_pairwise_embed_cache = cache
                logger.info(
                    "批量互查：已按文件预计算 BGE 切块向量，共 %d 篇，避免两两重复编码",
                    len(cache),
                )
        except Exception as e:
            logger.warning("批量互查预计算向量失败，将退回按对编码: %s", str(e))
            batch_pairwise_embed_cache = None
    elif not is_llm_only:
        progress_callback(28, "当前配置跳过批量向量预计算")

    batch_forward_segments: Optional[Dict[str, Dict[str, List[Dict[str, Any]]]]] = None
    if (
        batch_pairwise_embed_cache
        and bool(getattr(settings, "PLAGIARISM_BATCH_USE_UNIFIED_VECTOR_POOL", True))
    ):
        try:
            progress_callback(32, "构建临时向量池（篇间块检索）…")
            from app.plagiarism.batch_mutual_vector_pool import BatchMutualVectorPool

            max_cd = int(getattr(settings, "PLAGIARISM_PAIRWISE_MAX_DOC_CHUNKS_TO_SCORE", 120) or 120)
            top_k_cap = max(1, int(getattr(settings, "PLAGIARISM_VECTOR_TOP_K", 20) or 20))
            _pool = BatchMutualVectorPool(batch_pairwise_embed_cache, max_cd)
            batch_forward_segments = _pool.precompute_forward_by_query(top_k_cap)
            del _pool
            progress_callback(35, "临时向量池完成")
        except Exception as e:
            logger.warning("批量互查临时向量池失败，回退按对块乘: %s", str(e))
            batch_forward_segments = None

    progress_callback(36, "近重复聚类与互查指纹…")
    base_content_keys: Dict[str, str] = {
        fn: _batch_body_content_key(txt) for fn, txt in file_texts.items()
    }
    content_key_by_fn: Dict[str, str] = _batch_cluster_near_duplicate_keys(
        file_texts, similarity_service, base_content_keys
    )
    batch_peer_simhashes: Optional[Dict[str, int]] = None
    if not is_llm_only and bool(getattr(settings, "PLAGIARISM_USE_FINGERPRINT", True)):
        try:
            from app.plagiarism.fingerprint import FingerprintIndex

            _fp_batch = FingerprintIndex(db)
            batch_peer_simhashes = {}
            for fn, txt in file_texts.items():
                _, qsent, _ = file_parse_info[fn]
                h = int(_fp_batch.get_simhash_for_doc(qsent) or 0)
                if not h:
                    h = int(_fp_batch.simhash_plain_text(txt or "") or 0)
                batch_peer_simhashes[fn] = h
        except Exception as e:
            logger.warning("批量互查预计算 SimHash 失败，将不做两两指纹粗筛: %s", str(e))
            batch_peer_simhashes = None
    batch_pair_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    k_top = int(getattr(settings, "PLAGIARISM_BATCH_MUTUAL_TOP_K_PER_DOC", 0) or 0)
    topk_by_fn: Optional[Dict[str, Set[str]]] = None
    lexical_only_pairs: Set[Tuple[str, str]] = set()
    if k_top > 0 and not is_llm_only and batch_peer_simhashes:
        from app.plagiarism.fingerprint.index import _hamming

        names = list(file_texts.keys())
        topk_by_fn = {}
        for fn in names:
            hi = int(batch_peer_simhashes.get(fn) or 0)
            scored: List[Tuple[int, str]] = []
            for other in names:
                if other == fn:
                    continue
                ho = int(batch_peer_simhashes.get(other) or 0)
                dist = _hamming(hi, ho) if (hi and ho) else 999
                scored.append((dist, other))
            scored.sort(key=lambda x: (x[0], x[1]))
            take = min(k_top, len(scored))
            topk_by_fn[fn] = {o for _, o in scored[:take]}
    elif k_top > 0 and not is_llm_only:
        logger.warning(
            "PLAGIARISM_BATCH_MUTUAL_TOP_K_PER_DOC>0 但 SimHash 不可用，Top-K 门控已关闭",
        )

    def _batch_apply_lexical_only_pair(fn: str, oth: str) -> None:
        tx = file_texts[fn]
        otx = file_texts[oth]
        ka_ = content_key_by_fn[fn]
        kb_ = content_key_by_fn[oth]
        ck = tuple(sorted((ka_, kb_)))
        ofwd = f"batch_{oth}"
        orev = f"batch_{fn}"
        t_sim, o_sim = _batch_sim_text_pair(tx, otx)
        sim = round(similarity_service.calculate_similarity(t_sim, o_sim) * 100, 2)
        segs = (
            similarity_service.find_similar_segments(tx, otx)
            if sim >= 15
            else []
        )
        all_results[fn].append({
            "doc_id": ofwd,
            "filename": oth,
            "similarity": sim,
            "similar_segments": segs,
            "source": "batch_lexical",
        })
        all_results[oth].append({
            "doc_id": orev,
            "filename": fn,
            "similarity": sim,
            "similar_segments": _swap_similar_segments_for_batch(segs),
            "source": "batch_lexical",
        })
        batch_pair_cache[ck] = {
            "sim": sim,
            "seg_by_key": {
                ka_: segs,
                kb_: _swap_similar_segments_for_batch(segs),
            },
        }

    def _batch_run_mixed_compare_pair(filename: str, other_filename: str) -> None:
        text = file_texts[filename]
        other_text = file_texts[other_filename]
        ka = content_key_by_fn[filename]
        kb = content_key_by_fn[other_filename]
        ck_pair = tuple(sorted((ka, kb)))
        oid_fwd = f"batch_{other_filename}"
        oid_rev = f"batch_{filename}"

        def _fallback_pair() -> Tuple[float, List[Any]]:
            t_sim, o_sim = _batch_sim_text_pair(text, other_text)
            sim = round(similarity_service.calculate_similarity(t_sim, o_sim) * 100, 2)
            segs = (
                similarity_service.find_similar_segments(text, other_text)
                if sim >= 15
                else []
            )
            return sim, segs

        r_fwd: Optional[Dict[str, Any]] = None
        r_rev: Optional[Dict[str, Any]] = None
        if is_llm_only:
            pr1, _ = run_llm_only_pipeline(
                text,
                [{"doc_id": oid_fwd, "filename": other_filename, "text": other_text}],
                llm_client_for_plagiarism,
                llm_query_text_full=file_parse_info[filename][2],
                llm_doc_texts_full={oid_fwd: file_parse_info[other_filename][2]},
            )
            pr2, _ = run_llm_only_pipeline(
                other_text,
                [{"doc_id": oid_rev, "filename": filename, "text": text}],
                llm_client_for_plagiarism,
                llm_query_text_full=file_parse_info[other_filename][2],
                llm_doc_texts_full={oid_rev: file_parse_info[filename][2]},
            )
            r_fwd = pr1[0] if pr1 else None
            r_rev = pr2[0] if pr2 else None
        else:
            pre_fwd: Optional[Dict[str, List[Dict[str, Any]]]] = None
            pre_rev: Optional[Dict[str, List[Dict[str, Any]]]] = None
            if batch_forward_segments is not None:
                seg_f = (batch_forward_segments.get(filename) or {}).get(other_filename)
                seg_r = (batch_forward_segments.get(other_filename) or {}).get(filename)
                if seg_f:
                    pre_fwd = {oid_fwd: seg_f}
                if seg_r:
                    pre_rev = {oid_rev: seg_r}
            pr1, _ = run_pipeline_with_meta(
                text,
                [{"doc_id": oid_fwd, "filename": other_filename, "text": other_text}],
                similarity_service,
                query_sentences=file_parse_info[filename][1],
                llm_client=llm_client_for_plagiarism,
                llm_query_text_full=file_parse_info[filename][2],
                llm_doc_texts_full={oid_fwd: file_parse_info[other_filename][2]},
                batch_mode=False,
                use_vector=eff_use_vector,
                use_reranker=use_reranker,
                use_llm_judge=use_llm_judge,
                pairwise_in_memory=True,
                pairwise_embed_cache=batch_pairwise_embed_cache,
                pairwise_query_side_key=filename,
                pairwise_prebuilt_by_paper=pre_fwd,
                pairwise_peer_simhashes=batch_peer_simhashes,
            )
            pr2, _ = run_pipeline_with_meta(
                other_text,
                [{"doc_id": oid_rev, "filename": filename, "text": text}],
                similarity_service,
                query_sentences=file_parse_info[other_filename][1],
                llm_client=llm_client_for_plagiarism,
                llm_query_text_full=file_parse_info[other_filename][2],
                llm_doc_texts_full={oid_rev: file_parse_info[filename][2]},
                batch_mode=False,
                use_vector=eff_use_vector,
                use_reranker=use_reranker,
                use_llm_judge=use_llm_judge,
                pairwise_in_memory=True,
                pairwise_embed_cache=batch_pairwise_embed_cache,
                pairwise_query_side_key=other_filename,
                pairwise_prebuilt_by_paper=pre_rev,
                pairwise_peer_simhashes=batch_peer_simhashes,
            )
            r_fwd = pr1[0] if pr1 else None
            r_rev = pr2[0] if pr2 else None

        def _row_score(rec: Optional[Dict[str, Any]]) -> float:
            if not rec:
                return -1.0
            try:
                return float(rec.get("similarity") or 0)
            except (TypeError, ValueError):
                return -1.0

        s1 = _row_score(r_fwd)
        s2 = _row_score(r_rev)
        if s1 < 0 and s2 < 0:
            similarity_percent, segs_base = _fallback_pair()
            all_results[filename].append({
                "doc_id": oid_fwd,
                "filename": other_filename,
                "similarity": similarity_percent,
                "similar_segments": segs_base,
                "source": "batch",
            })
            all_results[other_filename].append({
                "doc_id": oid_rev,
                "filename": filename,
                "similarity": similarity_percent,
                "similar_segments": _swap_similar_segments_for_batch(segs_base),
                "source": "batch",
            })
            batch_pair_cache[ck_pair] = {
                "sim": similarity_percent,
                "seg_by_key": {
                    ka: segs_base,
                    kb: _swap_similar_segments_for_batch(segs_base),
                },
            }
            return

        use_rev = s2 > s1
        winner = r_rev if use_rev else r_fwd
        assert winner is not None
        similarity_percent = float(winner.get("similarity") or 0)
        raw_segs = winner.get("similar_segments") or []
        if use_rev:
            segs_for_other = raw_segs
            segs_for_filename = _swap_similar_segments_for_batch(raw_segs)
        else:
            segs_for_filename = raw_segs
            segs_for_other = _swap_similar_segments_for_batch(raw_segs)

        all_results[filename].append({
            "doc_id": oid_fwd,
            "filename": other_filename,
            "similarity": similarity_percent,
            "similar_segments": segs_for_filename,
            "source": "batch",
        })
        all_results[other_filename].append({
            "doc_id": oid_rev,
            "filename": filename,
            "similarity": similarity_percent,
            "similar_segments": segs_for_other,
            "source": "batch",
        })
        batch_pair_cache[ck_pair] = {
            "sim": similarity_percent,
            "seg_by_key": {
                ka: segs_for_filename,
                kb: segs_for_other,
            },
        }

    progress_callback(38, "开始两两互查…")
    for idx in range(len(file_list)):
        filename, text = file_list[idx]
        for other_idx in range(idx + 1, len(file_list)):
            other_filename, other_text = file_list[other_idx]
            try:
                current_comparison += 1
                if external_progress is not None and total_comparisons > 0:
                    ext_pct = 38 + int((50 * current_comparison) / max(total_comparisons, 1))
                    external_progress(min(88, ext_pct), f"互查 {current_comparison}/{total_comparisons}")
                if current_comparison % 50 == 0 or current_comparison == total_comparisons:
                    percent = (current_comparison * 100) // total_comparisons if total_comparisons > 0 else 0
                    logger.debug(f"相似度比较进度: {current_comparison}/{total_comparisons} ({percent}%)")

                oid_fwd = f"batch_{other_filename}"
                oid_rev = f"batch_{filename}"

                ka = content_key_by_fn[filename]
                kb = content_key_by_fn[other_filename]
                if ka == kb:
                    pc = int(getattr(settings, "PLAGIARISM_SELF_CHECK_PREVIEW_CHARS", 1200) or 1200)
                    seg_same = [
                        {
                            "text1_segment": (text or "")[:pc],
                            "text2_segment": (other_text or "")[:pc],
                            "similarity": 100.0,
                        }
                    ]
                    all_results[filename].append({
                        "doc_id": oid_fwd,
                        "filename": other_filename,
                        "similarity": 100.0,
                        "similar_segments": seg_same,
                        "source": "batch",
                    })
                    all_results[other_filename].append({
                        "doc_id": oid_rev,
                        "filename": filename,
                        "similarity": 100.0,
                        "similar_segments": _swap_similar_segments_for_batch(seg_same),
                        "source": "batch",
                    })
                    continue

                ck_pair = tuple(sorted((ka, kb)))
                if ck_pair in batch_pair_cache:
                    ent = batch_pair_cache[ck_pair]
                    sim_cached = float(ent["sim"])
                    segs_f = ent["seg_by_key"][ka]
                    segs_o = ent["seg_by_key"][kb]
                    all_results[filename].append({
                        "doc_id": oid_fwd,
                        "filename": other_filename,
                        "similarity": sim_cached,
                        "similar_segments": segs_f,
                        "source": "batch",
                    })
                    all_results[other_filename].append({
                        "doc_id": oid_rev,
                        "filename": filename,
                        "similarity": sim_cached,
                        "similar_segments": segs_o,
                        "source": "batch",
                    })
                    continue

                if (
                    not is_llm_only
                    and topk_by_fn is not None
                    and other_filename not in topk_by_fn[filename]
                    and filename not in topk_by_fn[other_filename]
                ):
                    _batch_apply_lexical_only_pair(filename, other_filename)
                    lexical_only_pairs.add(tuple(sorted((filename, other_filename))))
                    continue

                _batch_run_mixed_compare_pair(filename, other_filename)
            except Exception:
                logger.warning(f"比较文件失败: {filename} vs {other_filename}", exc_info=True)
                continue

    expand_thr = float(getattr(settings, "PLAGIARISM_BATCH_MUTUAL_EXPAND_IF_MAX_DEEP_LT", 0) or 0)
    if (
        expand_thr > 0
        and topk_by_fn is not None
        and not is_llm_only
        and lexical_only_pairs
    ):
        progress_callback(89, "Top-K 补跑深度互查…")

        def _max_batch_deep_sim(fn: str) -> float:
            best = -1.0
            for r in all_results.get(fn) or []:
                if r.get("source") != "batch":
                    continue
                try:
                    best = max(best, float(r.get("similarity") or 0))
                except (TypeError, ValueError):
                    pass
            return best

        redo: List[Tuple[str, str]] = []
        for pair in sorted(lexical_only_pairs):
            a, b = pair[0], pair[1]
            if _max_batch_deep_sim(a) < expand_thr or _max_batch_deep_sim(b) < expand_thr:
                redo.append((a, b))

        for filename, other_filename in redo:
            ka = content_key_by_fn[filename]
            kb = content_key_by_fn[other_filename]
            ck_pair = tuple(sorted((ka, kb)))
            all_results[filename] = [
                r for r in all_results[filename]
                if not (r.get("filename") == other_filename and r.get("source") == "batch_lexical")
            ]
            all_results[other_filename] = [
                r for r in all_results[other_filename]
                if not (r.get("filename") == filename and r.get("source") == "batch_lexical")
            ]
            if ck_pair in batch_pair_cache:
                del batch_pair_cache[ck_pair]
            try:
                _batch_run_mixed_compare_pair(filename, other_filename)
            except Exception:
                logger.warning(
                    "批量补跑深度失败: %s vs %s",
                    filename,
                    other_filename,
                    exc_info=True,
                )

    progress_callback(90, "整理查重结果...")

    formatted_results = {}
    total_files_count = len(file_texts)
    for filename, results in all_results.items():
        results.sort(key=lambda x: x["similarity"], reverse=True)

        formatted_results[filename] = {
            "original_file": filename,
            "total_docs_checked": total_files_count - 1,
            "results": results
        }

    progress_callback(100, "查重完成")

    all_results_fmt = formatted_results

    out_final = _batch_attach_total_wall(
        {
            "results": all_results_fmt,
            "failed_files": failed_files,
            "summary": {
                "total_files": len(named_inputs),
                "successful_files": len(all_results_fmt),
                "failed_files_count": len(failed_files),
            },
            "batch_compare_mode": "mutual",
        },
        _batch_wall_t0,
    )
    logger.info(
        "批量查重完成 mutual: 成功 %s 个文件，失败 %s 个，总耗时 %.3fs",
        len(all_results_fmt),
        len(failed_files),
        float(out_final.get("batch_request_wall_seconds") or 0.0),
    )
    return out_final


@router.post("/similarity-batch")
async def quick_check_similarity_batch(
    files: List[UploadFile] = File(...),
    check_mode: Optional[str] = Form(None),
    use_vector: Optional[bool] = Form(None),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
    batch_compare_mode: Optional[str] = Form("mutual"),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """批量查重：mutual=本批两两互查；vs_history=每篇与历史库比对（同步）。"""
    try:
        logger.info(f"收到批量查重请求，文件数量: {len(files) if files else 0}")
        try:
            logger.info(
                "查重开关(批量): batch_compare_mode=%s, check_mode=%s, use_vector=%s, use_reranker=%s, use_llm_judge=%s, max_docs=%s",
                batch_compare_mode,
                check_mode,
                use_vector,
                use_reranker,
                use_llm_judge,
                max_docs,
            )
        except Exception:
            pass

        if not files or len(files) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请至少上传一个文件"
            )

        named_inputs: List[Tuple[str, bytes]] = []
        for file in files:
            if not file or not file.filename:
                continue
            safe = os.path.basename(file.filename)
            content = await file.read()
            named_inputs.append((safe, content))

        if not named_inputs:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="未读取到任何文件",
            )

        try:
            return await _similarity_batch_core(
                named_inputs,
                db,
                use_reranker,
                use_llm_judge,
                None,
                check_mode=check_mode or "mixed",
                use_vector=use_vector,
                batch_compare_mode=batch_compare_mode or "mutual",
                max_docs=max_docs,
                exclude_doc_id=exclude_doc_id,
            )
        except ValueError as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(e),
            ) from e

    except HTTPException:
        raise
    except Exception as e:
        logger.error("批量查重API出错", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"批量查重失败: {str(e)}"
        )


def _execute_similarity_batch_background(task_id: str) -> None:
    work_dir: Optional[str] = None
    try:
        db = SessionLocal()
        try:
            row = db.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if not row:
                return
            work_dir = row.temp_file_path
            row.status = PlagiarismTaskStatus.RUNNING
            row.progress_percent = 2
            row.progress_message = "批量任务已开始…"
            db.commit()
        finally:
            db.close()

        if not work_dir or not os.path.isdir(work_dir):
            raise FileNotFoundError("批量任务工作目录不存在")

        manifest_path = Path(work_dir) / "_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        check_mode = manifest.get("check_mode") or "mixed"
        use_vector = manifest.get("use_vector")
        use_reranker = manifest.get("use_reranker")
        use_llm_judge = manifest.get("use_llm_judge")
        batch_compare_mode = manifest.get("batch_compare_mode") or "mutual"
        max_docs_m = manifest.get("max_docs")
        exclude_doc_id_m = manifest.get("exclude_doc_id")
        names: List[str] = list(manifest.get("files") or [])
        mx = int(settings.MAX_FILE_SIZE)
        named_inputs: List[Tuple[str, bytes]] = []
        for name in names:
            p = Path(work_dir) / name
            if not p.is_file():
                continue
            data = p.read_bytes()
            if len(data) > mx:
                continue
            named_inputs.append((name, data))

        def ext_progress(pct: int, msg: str) -> None:
            _patch_plagiarism_task_row(
                task_id,
                progress_percent=min(99, max(0, int(pct))),
                progress_message=(msg or "")[:900] if msg else None,
            )

        async def _run() -> Dict[str, Any]:
            db2 = SessionLocal()
            try:
                return await _similarity_batch_core(
                    named_inputs,
                    db2,
                    use_reranker,
                    use_llm_judge,
                    ext_progress,
                    check_mode=check_mode,
                    use_vector=use_vector,
                    batch_compare_mode=batch_compare_mode,
                    max_docs=int(max_docs_m) if max_docs_m is not None else None,
                    exclude_doc_id=int(exclude_doc_id_m) if exclude_doc_id_m is not None else None,
                )
            finally:
                db2.close()

        out = asyncio.run(_run())

        wall_suffix = ""
        if isinstance(out, dict):
            bw = out.get("batch_request_wall_seconds")
            if isinstance(bw, (int, float)):
                wall_suffix = f"，总耗时 {float(bw):.1f}s"

        _patch_plagiarism_task_row(
            task_id,
            result_json=_json_dumps_task_result(out),
            status=PlagiarismTaskStatus.COMPLETED,
            progress_percent=100,
            progress_message=("完成" + wall_suffix)[:900],
        )
    except Exception as e:
        logger.exception("batch async task %s failed", task_id)
        _patch_plagiarism_task_row(
            task_id,
            status=PlagiarismTaskStatus.FAILED,
            error_message=str(e) or "任务失败",
            progress_message=(str(e) or "任务失败")[:500],
        )
    finally:
        _unlink_plagiarism_temp(work_dir)
        dbc = SessionLocal()
        try:
            row = dbc.query(PlagiarismCheckTask).filter(PlagiarismCheckTask.id == task_id).first()
            if row:
                row.temp_file_path = None
                dbc.commit()
        finally:
            dbc.close()


@router.post("/similarity-batch/async")
async def quick_check_similarity_batch_async(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    check_mode: Optional[str] = Form(None),
    use_vector: Optional[bool] = Form(None),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
    batch_compare_mode: Optional[str] = Form("mutual"),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    db: Session = Depends(get_db),
):
    """批量查重异步：mutual=两两互查；vs_history=每篇对历史库。返回 task_id 轮询 GET /task/{id}。"""
    if not files or len(files) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件",
        )

    task_id = str(uuid.uuid4())
    work_dir = Path(settings.UPLOAD_DIR) / "plagiarism_batch" / task_id
    work_dir.mkdir(parents=True, exist_ok=True)

    manifest_files: List[str] = []
    fp0 = FileProcessor()
    max_size = int(settings.MAX_FILE_SIZE)

    for file in files:
        if not file or not file.filename:
            continue
        safe = os.path.basename(file.filename)
        if safe.startswith("~$"):
            continue
        if not safe.endswith((".doc", ".docx")):
            continue
        content = await file.read()
        if len(content) > max_size:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件 {safe} 超过大小限制（最大 {max_size / 1024 / 1024:.1f}MB）",
            )
        if safe.lower().endswith(".docx"):
            try:
                _validate_quick_check_file_bytes(fp0, content, safe)
            except ValueError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e

        dest = work_dir / safe
        dest.write_bytes(content)
        manifest_files.append(safe)

    if not manifest_files:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="没有可处理的 Word 文件",
        )

    manifest = {
        "files": manifest_files,
        "check_mode": (check_mode or "mixed").strip().lower(),
        "use_vector": bool(use_vector) if use_vector is not None else True,
        "use_reranker": bool(use_reranker) if use_reranker is not None else True,
        "use_llm_judge": bool(use_llm_judge) if use_llm_judge is not None else False,
        "batch_compare_mode": (batch_compare_mode or "mutual").strip().lower(),
        "max_docs": max_docs,
        "exclude_doc_id": exclude_doc_id,
    }
    (work_dir / "_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False),
        encoding="utf-8",
    )

    row = PlagiarismCheckTask(
        id=task_id,
        mode="batch",
        status=PlagiarismTaskStatus.PENDING,
        progress_percent=0,
        progress_message="排队中…",
        temp_file_path=str(work_dir.resolve()),
        original_filename=f"batch:{len(manifest_files)}",
    )
    db.add(row)
    db.commit()

    background_tasks.add_task(_execute_similarity_batch_background, task_id)

    return {
        "task_id": task_id,
        "status": "pending",
        "poll_url": f"/api/quick-check/task/{task_id}",
    }


@router.get("/similarity/stream")
async def quick_check_similarity_stream():
    """
    流式快速查重进度
    """
    from sse_starlette.sse import EventSourceResponse

    async def progress_generator():
        """生成进度事件"""
        progress_data = {
            "progress": 0,
            "message": "准备开始查重...",
            "status": "waiting"
        }

        # 阶段1: 文件解析 (0-20%)
        for i in range(0, 21, 5):
            progress_data["progress"] = i
            progress_data["message"] = f"解析文档内容... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.3)

        # 阶段2: 获取历史文档 (20-40%)
        for i in range(25, 41, 5):
            progress_data["progress"] = i
            progress_data["message"] = f"获取历史文档库... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.4)

        # 阶段3: 文档对比 (40-90%)
        comparison_steps = [
            "对比历史文档 1/10...",
            "对比历史文档 2/10...",
            "对比历史文档 3/10...",
            "对比教师文档 1/5...",
            "对比教师文档 2/5...",
            "对比批量结果 1/3...",
            "对比批量结果 2/3...",
            "分析相似段落...",
            "计算相似度分数...",
        ]

        base_progress = 40
        step_progress = 50 / len(comparison_steps)

        for idx, step in enumerate(comparison_steps):
            progress = int(base_progress + (idx * step_progress))
            progress_data["progress"] = progress
            progress_data["message"] = step
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.8)

        # 阶段4: 生成结果 (90-100%)
        for i in range(95, 101, 1):
            progress_data["progress"] = i
            progress_data["message"] = f"生成查重报告... {i}%"
            progress_data["status"] = "running"

            yield {
                "event": "progress",
                "data": json.dumps(progress_data, ensure_ascii=False)
            }
            await asyncio.sleep(0.2)

        # 发送完成事件
        progress_data["progress"] = 100
        progress_data["status"] = "completed"
        progress_data["message"] = "查重完成！"
        yield {
            "event": "complete",
            "data": json.dumps(progress_data, ensure_ascii=False)
        }

    return EventSourceResponse(progress_generator())


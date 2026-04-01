"""
Quick Check API routes - Similarity checking and scoring without login
"""
import os
import asyncio
import uuid
from pathlib import Path
import time
import json
from typing import Optional, List, Dict, Any, Tuple
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form, BackgroundTasks
from sqlalchemy.orm import Session
from app.database import get_db, SessionLocal
from app.models.history_document import HistoryDocument
from app.models.plagiarism_task import PlagiarismCheckTask, PlagiarismTaskStatus
from app.models.llm_config import UserLLMConfig
from app.models.grading import GradingRule
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.plagiarism.preprocess import DocumentParser
from app.plagiarism.exceptions import PlagiarismPreprocessError
from app.plagiarism.pipeline import run_pipeline, run_pipeline_with_meta
from app.plagiarism.llm_only import run_llm_only_pipeline
from app.core.llm_integration.client import LLMClient
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.logger import get_logger
from concurrent.futures import ThreadPoolExecutor
from app.core.prompt_config.loader import get_yaml_str

router = APIRouter(prefix="/api/quick-check", tags=["quick-check"])
_SCORING_YAML = Path(__file__).resolve().parent / "prompts" / "scoring.yaml"
logger = get_logger("quick_check")

# 创建线程池执行器
executor = ThreadPoolExecutor(max_workers=4)

# 创建DOC转换锁，确保顺序执行避免LibreOffice冲突
doc_conversion_lock = asyncio.Lock()

# 历史文档缓存（简单的内存缓存，避免频繁数据库查询）
_history_docs_cache: Dict[str, Any] = {}
_CACHE_TTL = 300  # 缓存有效期5分钟

def get_cached_history_docs(db: Session, max_docs: Optional[int] = 100) -> List[HistoryDocument]:
    """获取缓存的历史文档，max_docs 为 None 时获取全部"""
    cache_key = f"history_docs_{max_docs if max_docs is not None else 'all'}"
    current_time = time.time()

    # 检查缓存是否存在且未过期
    if cache_key in _history_docs_cache:
        cache_data = _history_docs_cache[cache_key]
        if current_time - cache_data['timestamp'] < _CACHE_TTL:
            logger.debug(f"使用缓存的历史文档数据，包含 {len(cache_data['docs'])} 个文档")
            return cache_data['docs']

    # 缓存不存在或已过期，从数据库查询
    logger.debug("缓存未命中或已过期，从数据库查询历史文档")
    start_time = time.time()

    query = db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != ""
    ).order_by(HistoryDocument.created_at.desc())
    if max_docs is not None:
        query = query.limit(max_docs)
    docs = query.all()

    query_time = time.time() - start_time
    logger.debug(f"数据库查询历史文档完成，耗时: {query_time:.3f}秒，获取文档数量: {len(docs)}")

    # 更新缓存
    _history_docs_cache[cache_key] = {
        'docs': docs,
        'timestamp': current_time
    }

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
    try:
        from io import BytesIO
        from docx import Document
        from app.core.metadata_extractor.extractor import MetadataExtractor
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        import re

        doc = Document(BytesIO(content_to_use))

        template_end_idx = None
        for idx, para in enumerate(doc.paragraphs):
            ptxt = (para.text or "").strip()
            if "评阅人签字" in ptxt:
                template_end_idx = idx
                break

        report_title = ""
        try:
            meta = MetadataExtractor().extract_from_filename(name_to_use)
            report_title = meta.get("assignment_title", "") or ""
        except Exception:
            report_title = ""

        def normalize_text(t: str) -> str:
            t = re.sub(r"\s+", "", t or "")
            t = re.sub(r"[：:、，,。.（）()【】\[\]《》]", "", t)
            return t.lower()

        def is_report_title_match(paragraph_text: str) -> bool:
            if not report_title.strip():
                return False
            title_norm = normalize_text(report_title)
            para_norm = normalize_text(paragraph_text)
            if not title_norm or not para_norm:
                return False
            if title_norm in para_norm or para_norm in title_norm:
                return True
            if len(title_norm) > 5:
                half_len = len(title_norm) // 2
                return (
                    title_norm[:half_len] in para_norm
                    or title_norm[half_len:] in para_norm
                )
            return False

        content_start_idx = 0
        if template_end_idx is not None:
            if report_title.strip():
                search_start = template_end_idx + 1
                search_limit = min(search_start + 50, len(doc.paragraphs))
                found = None
                for idx in range(search_start, search_limit):
                    ptxt = (doc.paragraphs[idx].text or "").strip()
                    if not ptxt:
                        continue
                    if is_report_title_match(ptxt):
                        found = idx
                        break
                content_start_idx = found if found is not None else template_end_idx
            else:
                content_start_idx = template_end_idx

        start_exclusive = (content_start_idx or 0) + 1
        filtered_parts: List[str] = []
        for i, para in enumerate(doc.paragraphs):
            if i >= start_exclusive:
                ptxt = (para.text or "").strip()
                if ptxt:
                    filtered_parts.append(ptxt)

        table_anchor_map = {}
        try:
            converter = DocumentStructureConverter()
            table_anchor_map = converter._get_table_anchor_paragraph_indices(doc)
        except Exception:
            table_anchor_map = {}

        for table_idx, table in enumerate(doc.tables):
            anchor = table_anchor_map.get(table_idx)
            if anchor is not None and anchor <= content_start_idx:
                continue
            try:
                table_md = file_processor._table_to_markdown(table)
            except Exception:
                table_md = ""
            if table_md and table_md.strip():
                filtered_parts.append(table_md)

        filtered_raw = "\n".join(filtered_parts).strip()
        if not filtered_raw:
            return None

        parser = DocumentParser()
        sentences_full = parser._raw_to_sentences(filtered_raw, paper_id="")
        return (filtered_raw, sentences_full)
    except Exception:
        return None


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
        llm_config = (
            db.query(UserLLMConfig)
            .filter(UserLLMConfig.user_id == 1, UserLLMConfig.is_active == True)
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
    MAX_SIZE = 100 * 1024 * 1024
    if len(file_content) > MAX_SIZE:
        raise ValueError(f"文件大小超过{MAX_SIZE / 1024 / 1024}MB")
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
        if os.path.isfile(path):
            os.unlink(path)
    except OSError:
        pass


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


def _execute_plagiarism_llm_only_background(task_id: str) -> None:
    temp_path: Optional[str] = None
    try:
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
                    "pipeline_meta": {"mode": "llm_only", "empty_library": True, "async": True},
                }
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
                    "pipeline_meta": {"mode": "llm_only", "no_candidates": True, "async": True},
                }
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
        payload = {
            "original_file": fname,
            "total_docs_checked": len(results),
            "results": results,
            "pipeline_meta": meta,
        }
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


@router.post("/similarity")
async def quick_check_similarity(
    file: UploadFile = File(...),
    max_docs: Optional[int] = Form(None),
    exclude_doc_id: Optional[int] = Form(None),
    use_vector: Optional[bool] = Form(None),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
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
            "查重开关(单文件): use_vector=%s, use_reranker=%s, use_llm_judge=%s",
            use_vector,
            use_reranker,
            use_llm_judge,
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

    return {
        "original_file": file.filename,
        "total_docs_checked": len(results),
        "results": results,
        "pipeline_meta": pipeline_meta,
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
    受 PLAGIARISM_LLM_ONLY_* 配置约束（篇数上限、截断长度、并发等）。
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
            "纯大模型查重: max_docs=%s, exclude=%s, comparisons_cap=%s",
            max_docs,
            exclude_doc_id,
            getattr(settings, "PLAGIARISM_LLM_ONLY_MAX_COMPARISONS", 10),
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
    st = row.status
    status_str = st.value if isinstance(st, PlagiarismTaskStatus) else str(st)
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
    if row.status == PlagiarismTaskStatus.COMPLETED and row.result_json:
        try:
            out["result"] = json.loads(row.result_json)
        except json.JSONDecodeError:
            out["result"] = None
    return out


@router.post("/similarity-batch")
async def quick_check_similarity_batch(
    files: List[UploadFile] = File(...),
    use_reranker: Optional[bool] = Form(None),
    use_llm_judge: Optional[bool] = Form(None),
    db: Session = Depends(get_db)
):
    """批量快速查重：文件之间互相比较"""
    try:
        logger.info(f"收到批量查重请求，文件数量: {len(files) if files else 0}")
        try:
            logger.info(
                "查重开关(批量互查): use_reranker=%s, use_llm_judge=%s",
                use_reranker,
                use_llm_judge,
            )
        except Exception:
            pass
        
        if not files or len(files) == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请至少上传一个文件"
            )
        
        file_processor = FileProcessor()
        similarity_service = SimilarityService(db)

        # 初始化进度数据
        progress_data = {"progress": 0, "message": "开始批量查重...", "status": "running"}

        # 解析所有文件内容
        file_texts = {}
        failed_files = []  # 记录处理失败的文件
        total_files = len(files)

        def progress_callback(progress: int, message: str):
            nonlocal progress_data
            progress_data["progress"] = progress
            progress_data["message"] = message

        # 为相似度服务设置进度回调
        similarity_service.progress_callback = progress_callback

        for idx, file in enumerate(files):
            # 更新解析进度 (0-20%)
            parse_progress = int((idx / total_files) * 20)
            progress_callback(parse_progress, f"解析文件 {idx+1}/{total_files}: {file.filename}")
            if not file or not file.filename:
                logger.debug(f"跳过第 {idx+1} 个文件（无文件名）")
                continue

            # 清理文件名，确保不包含路径分隔符
            safe_filename = os.path.basename(file.filename)
            file.filename = safe_filename  # 更新文件名

            # Office 临时文件（~$ 开头）无需处理，通常为 0 字节或不可转换
            if safe_filename.startswith("~$"):
                logger.debug(f"跳过Office临时文件: {safe_filename}")
                failed_files.append({"filename": safe_filename, "reason": "Office临时文件(~$)，已跳过"})
                continue

            if not file.filename.endswith((".doc", ".docx")):
                logger.debug(f"跳过文件 {file.filename}（不是Word文档）")
                failed_files.append({"filename": safe_filename, "reason": "不是Word文档格式"})
                continue
            
            try:
                logger.debug(f"正在处理文件 {idx+1}/{len(files)}: {file.filename}")
                # 读取文件内容
                file_content = await file.read()
                file_size = len(file_content)
                logger.debug(f"文件 {file.filename} 大小: {file_size / 1024 / 1024:.2f} MB")
                
                # 验证文件大小
                MAX_SIZE = 100 * 1024 * 1024  # 100MB
                if file_size > MAX_SIZE:
                    logger.warning(f"文件 {file.filename} 超过大小限制，跳过")
                    failed_files.append({"filename": safe_filename, "reason": f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"})
                    continue
                
                if file_size == 0:
                    logger.warning(f"文件 {file.filename} 为空，跳过")
                    failed_files.append({"filename": safe_filename, "reason": "文件为空"})
                    continue
                
                # 解析文档内容
                try:
                    loop = asyncio.get_event_loop()

                    # 与单文件快检保持一致：优先裁切正文（评阅人签字+标题匹配），失败则第1页起全文。
                    # batch pipeline 只需要相似度文本（返回值第0项），sentences_full 暂不使用。
                    def _parse_one():
                        text_for_similarity, _, _ = parse_plagiarism_text_like_quick_check(
                            file_processor, file_content, file.filename
                        )
                        return text_for_similarity

                    if file.filename.lower().endswith(".docx"):
                        # 对于 .docx 文件进行内容验证（避免 python-docx 解析报错）
                        is_valid, validation_error = file_processor.validate_docx_content(file_content)
                        if not is_valid:
                            logger.warning(f"文件 {file.filename} 验证失败: {validation_error}，跳过")
                            failed_files.append({"filename": safe_filename, "reason": f"文件格式验证失败: {validation_error}"})
                            continue

                        text_for_similarity = await loop.run_in_executor(executor, _parse_one)
                    elif file.filename.lower().endswith(".doc"):
                        # DOC转换需要顺序执行，避免 LibreOffice 并发冲突
                        async with doc_conversion_lock:
                            text_for_similarity = await loop.run_in_executor(executor, _parse_one)
                    else:
                        continue  # Skip unsupported file formats

                    if text_for_similarity and text_for_similarity.strip():
                        file_texts[file.filename] = text_for_similarity
                        logger.debug(f"文件 {file.filename} 解析成功，文本长度: {len(text_for_similarity)}")
                    else:
                        logger.warning(f"文件 {file.filename} 解析后内容为空，跳过")
                        failed_files.append({"filename": safe_filename, "reason": "解析后内容为空"})
                except ValueError as parse_error:
                    # 对于已知的文件格式问题，给出更友好的错误信息
                    error_msg = str(parse_error)
                    if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
                        logger.warning(f"文件 {file.filename} 格式异常: {error_msg}，跳过")
                        failed_files.append({"filename": safe_filename, "reason": f"文件格式异常: {error_msg}"})
                    elif "LibreOffice" in error_msg or "DOC文件处理失败" in error_msg:
                        logger.warning(f"文件 {file.filename} 转换失败: {error_msg}，跳过")
                        failed_files.append({"filename": safe_filename, "reason": f"DOC文件转换失败: 请安装LibreOffice或转换为DOCX格式"})
                    else:
                        logger.error(
                            f"解析文件内容失败: {file.filename} - {error_msg}"
                        )
                        failed_files.append({"filename": safe_filename, "reason": f"解析失败: {error_msg}"})
                    continue
                except Exception as parse_error:
                    logger.error(
                        f"解析文件内容失败: {file.filename}",
                        exc_info=True
                    )
                    continue
                    
            except Exception as e:
                logger.error(
                    f"处理文件失败: {file.filename}",
                    exc_info=True
                )
                failed_files.append({"filename": safe_filename, "reason": f"处理失败: {str(e)}"})
                continue
    
        if not file_texts:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="没有成功解析的文件"
            )
        
        logger.info(f"成功解析 {len(file_texts)} 个文件，开始进行相似度比较...")
        
        all_results = {filename: [] for filename in file_texts.keys()}
        total_comparisons = len(file_texts) * (len(file_texts) - 1) // 2
        current_comparison = 0
        file_list = list(file_texts.items())

        llm_client_for_plagiarism = _build_plagiarism_llm_client(db)

        for idx in range(len(file_list)):
            filename, text = file_list[idx]
            for other_idx in range(idx + 1, len(file_list)):
                other_filename, other_text = file_list[other_idx]
                try:
                    current_comparison += 1
                    if current_comparison % 50 == 0 or current_comparison == total_comparisons:
                        percent = (current_comparison * 100) // total_comparisons if total_comparisons > 0 else 0
                        logger.debug(f"相似度比较进度: {current_comparison}/{total_comparisons} ({percent}%)")

                    comparison_docs = [{"doc_id": f"batch_{other_filename}", "filename": other_filename, "text": other_text}]
                    pipeline_results, _ = run_pipeline(
                        text,
                        comparison_docs,
                        similarity_service,
                        query_sentences=None,
                        llm_client=llm_client_for_plagiarism,
                        batch_mode=True,
                        use_reranker=use_reranker,
                        use_llm_judge=use_llm_judge,
                    )
                    result = pipeline_results[0] if pipeline_results else None
                    if result:
                        similarity_percent = result.get("similarity", 0)
                        similar_segments = result.get("similar_segments", [])
                    else:
                        similarity_percent = round(similarity_service.calculate_similarity(text, other_text) * 100, 2)
                        similar_segments = similarity_service.find_similar_segments(text, other_text) if similarity_percent >= 15 else []

                    all_results[filename].append({
                        "doc_id": f"batch_{other_filename}",
                        "filename": other_filename,
                        "similarity": similarity_percent,
                        "similar_segments": similar_segments,
                        "source": "batch"
                    })
                    all_results[other_filename].append({
                        "doc_id": f"batch_{filename}",
                        "filename": filename,
                        "similarity": similarity_percent,
                        "similar_segments": similar_segments,
                        "source": "batch"
                    })
                except Exception as e:
                    logger.warning(f"比较文件失败: {filename} vs {other_filename}", exc_info=True)
                    continue
        
        # 更新完成进度
        progress_callback(90, "整理查重结果...")

        # 格式化结果并排序
        formatted_results = {}
        total_files_count = len(file_texts)
        for filename, results in all_results.items():
            # 按相似度降序排序
            results.sort(key=lambda x: x["similarity"], reverse=True)

            formatted_results[filename] = {
                "original_file": filename,
                "total_docs_checked": total_files_count - 1,  # 减去自己，显示与其他文件的对比数量
                "results": results
            }

        # 完成
        progress_callback(100, "查重完成")
        
        all_results = formatted_results

        logger.info(f"批量查重完成，成功处理 {len(all_results)} 个文件，失败 {len(failed_files)} 个文件")

        # 返回结果包含成功和失败的文件信息
        return {
            "results": all_results,
            "failed_files": failed_files,
            "summary": {
                "total_files": len(files),
                "successful_files": len(all_results),
                "failed_files_count": len(failed_files)
            }
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error("批量查重API出错", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"批量查重失败: {str(e)}"
        )


@router.post("/score")
async def quick_check_score(
    file: UploadFile = File(...),
    use_grading_rules: bool = Form(False),
    course_name: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """快速评分：默认量表或按课程规则评分"""
    # 验证文件
    if not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件"
        )
    
    file_processor = FileProcessor()
    file_content = await file.read()
    file_size = len(file_content)
    
    # 验证文件大小（100MB限制）
    MAX_SIZE = 100 * 1024 * 1024  # 100MB
    if file_size > MAX_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"
        )
    
    # 验证文件内容
    if file.filename.lower().endswith(".docx"):
        is_valid, validation_error = file_processor.validate_docx_content(file_content)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式验证失败: {validation_error}"
            )

    # 解析文档内容
    try:
        text = await asyncio.get_event_loop().run_in_executor(
            executor, file_processor.parse_file_content, file_content, file.filename, 1
        )
    except ValueError as e:
        # 对于文件格式问题，给出更明确的错误信息
        error_msg = str(e)
        if "损坏" in error_msg or "验证失败" in error_msg or "NULL" in error_msg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"文件格式异常，无法解析: {error_msg}"
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"文件解析失败: {error_msg}"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件解析失败: {str(e)}"
        )
    
    # 使用默认评分标准（可被 use_grading_rules 覆盖）
    default_criteria = """
    指标体系 	 最高分值 	 评分标准 
    专业术语列表 	 10 	 一个1分； 
    发展历史 	 10 	 太简单，扣3-5分；不按年代编写的，扣3分； 
    相关理论、技术及算法介绍 	 30 	 没有图、表、公式，扣10分；太简单的，扣5-10分；没有改进算法的（只有一个传统算法），扣5分； 
    应用案例及分析 	 20 	 2个案例，每个案例得10分；没有分析，每个案例扣5分； 
    相关技术的未来发展趋势及你的评价 	 10 	 没有自己的观点，扣5分； 
    必读经典著作 	 5 	 1篇1分； 
    必读经典论文 	 5 	 1篇1分； 
    参考文献 	 10 	 1篇1分；格式不正确，扣1分；没有引用，扣1分；5年前的大于5篇，扣1分；外文小于等于3篇，扣1分；
    """
    
    llm_config = db.query(UserLLMConfig).filter(
        UserLLMConfig.user_id == 1,
        UserLLMConfig.is_active == True
    ).first()
    if llm_config:
        api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
        llm_client = LLMClient(
            api_key=api_key,
            api_base=llm_config.api_base,
            model=llm_config.model,
            timeout=llm_config.timeout,
            max_retries=llm_config.max_retries
        )
    else:
        llm_client = LLMClient()
    
    criteria_text = default_criteria
    scoring_mode = "default_criteria"
    if use_grading_rules:
        query = db.query(GradingRule).filter(GradingRule.is_active == True)
        if course_name:
            query = query.filter(GradingRule.course_name == course_name)
        rules = query.order_by(GradingRule.priority.desc()).all()
        if not rules:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="未找到可用评分规则，请先创建并启用规则，或取消 use_grading_rules"
            )
        lines = []
        for idx, rule in enumerate(rules, start=1):
            lines.append(
                f"{idx}. 章节: {rule.section_type}；满分: {rule.max_score}；说明: {rule.description or '无'}"
            )
            lines.append(f"   检查要求: {rule.prompt_template}")
        criteria_text = "\n".join(lines)
        scoring_mode = "grading_rules"

    text_preview = text[:8000]
    prompt = get_yaml_str(_SCORING_YAML, "quick_check_user").format(
        scoring_mode=scoring_mode,
        criteria_text=criteria_text,
        text_preview=text_preview,
    )

    try:
        # 调用LLM进行评分
        system_message = {
            "role": "system",
            "content": get_yaml_str(_SCORING_YAML, "system"),
        }
        user_message = {
            "role": "user",
            "content": prompt
        }
        content = await llm_client.call_api([system_message, user_message], temperature=0.7)
        
        if not content:
            raise Exception("Empty response from LLM")
        
        # 提取总得分（兼容中英文冒号）
        import re
        score_match = re.search(r"总得分[：:]\s*(\d+)", content)
        score = int(score_match.group(1)) if score_match else 0
        
        return {
            "original_file": file.filename,
            "scoring_mode": scoring_mode,
            "course_name": course_name,
            "score_result": {
                "score": score,
                "detailed_reasoning": content,
                "success": True
            }
        }
    except Exception as e:
        logger.warning(f"LLM评分失败: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="评分功能暂时不可用，请联系管理员配置LLM API。"
        )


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


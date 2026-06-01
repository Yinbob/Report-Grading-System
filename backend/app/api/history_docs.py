"""
History Documents API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from app.database import get_db
from app.models.history_document import HistoryDocument
from app.schemas.history_document import HistoryDocumentResponse, HistoryDocumentListResponse
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.api.quick_check import clear_history_docs_cache, parse_plagiarism_text_like_quick_check
from app.plagiarism.sync_index import index_history_document, remove_history_document_index
import os
import hashlib
import re
from app.plagiarism.fingerprint import FingerprintIndex
from app.plagiarism.fingerprint.index import _hamming

router = APIRouter(prefix="/api/history-docs", tags=["history-docs"])

def _history_content_key(text: str) -> str:
    """
    入库判重用的稳定内容指纹：尽量抵抗空白/换行差异。
    仅用于“同稿/副本”拦截，不替代相似度算法。
    """
    t = (text or "").strip()
    if not t:
        return ""
    # 把所有空白折叠为单空格，再去掉空格，减少解析差异影响
    t = re.sub(r"\s+", " ", t)
    t2 = re.sub(r"\s+", "", t)
    return hashlib.sha256(t2.encode("utf-8")).hexdigest()

def _simhash_for_history_text(fp: FingerprintIndex, text: str) -> int:
    try:
        return int(fp.simhash_plain_text(text or "") or 0)
    except Exception:
        return 0


@router.get("", response_model=HistoryDocumentListResponse)
async def get_history_documents(
    db: Session = Depends(get_db)
):
    """获取历史文档列表"""
    documents = db.query(HistoryDocument).order_by(HistoryDocument.created_at.desc()).all()
    
    response_documents = []
    for doc in documents:
        try:
            response_data = HistoryDocumentResponse.model_validate(doc)
        except AttributeError:
            response_data = HistoryDocumentResponse.from_orm(doc)
        response_documents.append(response_data)
    
    return HistoryDocumentListResponse(
        documents=response_documents,
        total=len(response_documents)
    )


@router.post("", response_model=HistoryDocumentResponse)
async def upload_history_document(
    file: UploadFile = File(...),
    duplicate_threshold: Optional[float] = Form(0.98),
    db: Session = Depends(get_db)
):
    """上传文档到历史文档库，duplicate_threshold 为重复判定阈值(0.5-1.0)，默认0.98"""
    safe_name = os.path.basename(file.filename or "")
    if not safe_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="文件名为空"
        )
    # Office 临时文件不入库
    if safe_name.startswith("~$"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Office临时文件(~$)不允许入库"
        )
    # 验证文件
    if not safe_name.endswith((".doc", ".docx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="只支持上传.doc和.docx文件"
        )
    
    file_processor = FileProcessor()
    file_content = await file.read()
    file_size = len(file_content)
    
    # 验证文件大小（100MB限制，用于历史文档库）
    MAX_SIZE = 100 * 1024 * 1024  # 100MB
    if file_size > MAX_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"文件大小超过{MAX_SIZE / 1024 / 1024}MB"
        )
    
    # 解析文档内容（与快检单文件查重相同：模板「评阅人签字+题目」优先，失败则第 1 页全文）
    try:
        text_content, _, _ = parse_plagiarism_text_like_quick_check(
            file_processor, file_content, safe_name
        )
    except Exception:
        text_content = ""
    if not (text_content and text_content.strip()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="文档解析为空，禁止入库（请检查文档是否损坏/是否为扫描件/是否需要安装LibreOffice）"
        )

    # 与历史库查重：相似度>=threshold 视为重复
    threshold = 0.98 if duplicate_threshold is None else float(duplicate_threshold)
    if threshold < 0.5 or threshold > 1.0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重复判定阈值需在 0.5-1.0 之间（即50%-100%）"
        )
    if text_content and text_content.strip():
        existing_docs = db.query(HistoryDocument).filter(
            HistoryDocument.text_content.isnot(None),
            HistoryDocument.text_content != ""
        ).all()
        similarity_service = SimilarityService(db)
        fp = FingerprintIndex(db)
        h_cur = _simhash_for_history_text(fp, text_content)
        thr_h = int(fp.simhash_threshold)
        key_cur = _history_content_key(text_content)
        for doc in existing_docs:
            doc_text = doc.text_content or ""
            h_doc = _simhash_for_history_text(fp, doc_text)
            if h_cur and h_doc and _hamming(h_cur, h_doc) <= thr_h:
                sim = 0.9999
            elif key_cur and _history_content_key(doc_text) == key_cur:
                sim = 0.9999
            elif similarity_service.texts_near_duplicate(text_content, doc_text):
                sim = 0.9999
            else:
                sim = similarity_service.calculate_similarity(text_content, doc_text)
            if sim >= threshold:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"与历史文档「{doc.filename}」高度相似（{round(sim * 100, 1)}%），请勿重复上传"
                )

    # 保存文件
    file_path = await file_processor.save_file(
        file_content,
        safe_name,
        "history_docs"
    )
    
    # 创建历史文档记录
    history_doc = HistoryDocument(
        filename=safe_name,
        file_path=file_path,
        text_content=text_content,
        file_size=file_size,
        uploaded_by=None
    )
    
    db.add(history_doc)
    db.commit()
    db.refresh(history_doc)

    try:
        # 复用同一个 Session；索引起始页与入库正文一致（自第 1 页全文）
        index_history_document(db, str(history_doc.id), history_doc.file_path, start_from_page=1)
    except Exception:
        pass

    clear_history_docs_cache()

    try:
        response_data = HistoryDocumentResponse.model_validate(history_doc)
    except AttributeError:
        response_data = HistoryDocumentResponse.from_orm(history_doc)

    return response_data


@router.post("/batch")
async def upload_history_documents_batch(
    files: List[UploadFile] = File(...),
    duplicate_threshold: Optional[float] = Form(0.98),
    db: Session = Depends(get_db)
):
    """批量上传文档到历史文档库"""
    if not files or len(files) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件"
        )
    threshold = 0.98 if duplicate_threshold is None else float(duplicate_threshold)
    if threshold < 0.5 or threshold > 1.0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="重复判定阈值需在 0.5-1.0 之间（即50%-100%）"
        )
    file_processor = FileProcessor()
    similarity_service = SimilarityService(db)
    existing_docs = list(
        db.query(HistoryDocument).filter(
            HistoryDocument.text_content.isnot(None),
            HistoryDocument.text_content != ""
        ).all()
    )
    fp = FingerprintIndex(db)
    existing_keys = {
        str(d.id): _history_content_key(d.text_content or "") for d in existing_docs
    }
    existing_hashes = {
        str(d.id): _simhash_for_history_text(fp, d.text_content or "") for d in existing_docs
    }
    MAX_SIZE = 100 * 1024 * 1024
    success_count = 0
    failed_files = []
    seen_in_batch = set()
    for file in files:
        if not file or not file.filename:
            continue
        safe_name = os.path.basename(file.filename)
        if safe_name.startswith("~$"):
            failed_files.append({"filename": safe_name, "reason": "Office临时文件(~$)，已跳过"})
            continue
        # 同一次批量中按「文件名（basename，不含路径）」去重，与是否同一文件夹无关；
        # 若目录上传里不同子目录各有一个 report.docx，后处理的同名项会跳过。
        if safe_name in seen_in_batch:
            failed_files.append(
                {
                    "filename": safe_name,
                    "reason": "同一次批量上传中重复文件，已自动跳过",
                }
            )
            continue
        if not safe_name.endswith((".doc", ".docx")):
            failed_files.append({"filename": safe_name, "reason": "只支持.doc和.docx"})
            continue
        try:
            file_content = await file.read()
            size = len(file_content)
            if size > MAX_SIZE:
                failed_files.append({"filename": safe_name, "reason": "文件超过100MB"})
                continue
            try:
                text_content, _, _ = parse_plagiarism_text_like_quick_check(
                    file_processor, file_content, safe_name
                )
            except Exception:
                text_content = ""
            if not (text_content and text_content.strip()):
                failed_files.append({"filename": safe_name, "reason": "解析为空，已跳过"})
                continue
            if text_content and text_content.strip() and existing_docs:
                is_dup = False
                key_cur = _history_content_key(text_content)
                h_cur = _simhash_for_history_text(fp, text_content)
                thr_h = int(fp.simhash_threshold)
                for doc in existing_docs:
                    doc_text = doc.text_content or ""
                    key_doc = existing_keys.get(str(doc.id)) or _history_content_key(doc_text)
                    h_doc = existing_hashes.get(str(doc.id))
                    if h_doc is None:
                        h_doc = _simhash_for_history_text(fp, doc_text)
                        existing_hashes[str(doc.id)] = h_doc
                    if h_cur and h_doc and _hamming(int(h_cur), int(h_doc)) <= thr_h:
                        sim = 0.9999
                    elif key_cur and key_doc and key_cur == key_doc:
                        sim = 0.9999
                    elif similarity_service.texts_near_duplicate(text_content, doc_text):
                        sim = 0.9999
                    else:
                        sim = similarity_service.calculate_similarity(text_content, doc_text)
                    if sim >= threshold:
                        failed_files.append({"filename": safe_name, "reason": f"与「{doc.filename}」相似{round(sim*100,1)}%"})
                        is_dup = True
                        break
                if is_dup:
                    continue

            file_path = await file_processor.save_file(file_content, safe_name, "history_docs")
            history_doc = HistoryDocument(
                filename=safe_name,
                file_path=file_path,
                text_content=text_content,
                file_size=size,
                uploaded_by=None
            )
            db.add(history_doc)
            db.flush()
            existing_docs.append(history_doc)
            existing_keys[str(history_doc.id)] = _history_content_key(history_doc.text_content or "")
            existing_hashes[str(history_doc.id)] = _simhash_for_history_text(fp, history_doc.text_content or "")
            try:
                index_history_document(db, str(history_doc.id), history_doc.file_path, start_from_page=1)
            except Exception:
                pass
            success_count += 1
        except Exception as e:
            db.rollback()
            failed_files.append({"filename": safe_name, "reason": str(e)})
    try:
        db.commit()
    except OperationalError as e:
        db.rollback()
        failed_files.append({"filename": "__batch__", "reason": f"数据库提交失败: {e}"})
    clear_history_docs_cache()
    return {
        "success_count": success_count,
        "failed_files": failed_files,
        "message": f"成功上传{success_count}个，失败{len(failed_files)}个"
    }


@router.delete("/{doc_id}")
async def delete_history_document(
    doc_id: int,
    db: Session = Depends(get_db)
):
    """删除历史文档"""
    doc = db.query(HistoryDocument).filter(HistoryDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文档不存在"
        )
    
    # 删除文件
    if os.path.exists(doc.file_path):
        try:
            os.remove(doc.file_path)
        except Exception as e:
            from app.utils.logger import get_logger
            logger = get_logger("history_docs")
            logger.warning(f"删除文件失败: {doc.file_path}", exc_info=True)
    
    paper_id = str(doc.id)
    db.delete(doc)
    db.commit()

    try:
        remove_history_document_index(db, paper_id)
    except Exception:
        pass

    clear_history_docs_cache()

    return {"message": "文档已删除"}


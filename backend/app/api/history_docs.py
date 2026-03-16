"""
History Documents API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.history_document import HistoryDocument
from app.schemas.history_document import HistoryDocumentResponse, HistoryDocumentListResponse
from app.core.file_processor.processor import FileProcessor
from app.core.similarity.service import SimilarityService
from app.api.quick_check import clear_history_docs_cache
import os

router = APIRouter(prefix="/api/history-docs", tags=["history-docs"])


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
    # 验证文件
    if not file.filename.endswith((".doc", ".docx")):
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
    
    # 解析文档内容（先解析，用于重复检查）
    try:
        text_content = file_processor.parse_file_content(file_content, file.filename, start_from_page=5)
    except Exception as e:
        text_content = ""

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
        for doc in existing_docs:
            sim = similarity_service.calculate_similarity(text_content, doc.text_content or "")
            if sim >= threshold:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"与历史文档「{doc.filename}」高度相似（{round(sim * 100, 1)}%），请勿重复上传"
                )

    # 保存文件
    file_path = await file_processor.save_file(
        file_content,
        file.filename,
        "history_docs"
    )
    
    # 创建历史文档记录
    history_doc = HistoryDocument(
        filename=file.filename,
        file_path=file_path,
        text_content=text_content,
        file_size=file_size,
        uploaded_by=None
    )
    
    db.add(history_doc)
    db.commit()
    db.refresh(history_doc)

    # 清除历史文档缓存，确保下次查询时获取最新数据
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
    existing_docs = list(db.query(HistoryDocument).filter(
        HistoryDocument.text_content.isnot(None),
        HistoryDocument.text_content != ""
    ).all())
    MAX_SIZE = 100 * 1024 * 1024
    success_count = 0
    failed_files = []
    for file in files:
        if not file or not file.filename:
            continue
        safe_name = os.path.basename(file.filename)
        if not safe_name.endswith((".doc", ".docx")):
            failed_files.append({"filename": safe_name, "reason": "只支持.doc和.docx"})
            continue
        try:
            file_content = await file.read()
            if len(file_content) > MAX_SIZE:
                failed_files.append({"filename": safe_name, "reason": "文件超过100MB"})
                continue
            try:
                text_content = file_processor.parse_file_content(file_content, file.filename, start_from_page=5)
            except Exception:
                text_content = ""
            if text_content and text_content.strip() and existing_docs:
                is_dup = False
                for doc in existing_docs:
                    sim = similarity_service.calculate_similarity(text_content, doc.text_content or "")
                    if sim >= threshold:
                        failed_files.append({"filename": safe_name, "reason": f"与「{doc.filename}」相似{round(sim*100,1)}%"})
                        is_dup = True
                        break
                if is_dup:
                    continue
            file_path = await file_processor.save_file(file_content, file.filename, "history_docs")
            history_doc = HistoryDocument(
                filename=file.filename,
                file_path=file_path,
                text_content=text_content,
                file_size=len(file_content),
                uploaded_by=None
            )
            db.add(history_doc)
            db.flush()
            existing_docs.append(history_doc)
            success_count += 1
        except Exception as e:
            failed_files.append({"filename": safe_name, "reason": str(e)})
    db.commit()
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
    
    # 删除数据库记录
    db.delete(doc)
    db.commit()

    # 清除历史文档缓存，确保下次查询时获取最新数据
    clear_history_docs_cache()

    return {"message": "文档已删除"}


"""
History Documents API routes
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.history_document import HistoryDocument
from app.schemas.history_document import HistoryDocumentResponse, HistoryDocumentListResponse
from app.core.file_processor.processor import FileProcessor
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
    db: Session = Depends(get_db)
):
    """上传文档到历史文档库"""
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
    
    # 保存文件
    file_path = await file_processor.save_file(
        file_content,
        file.filename,
        "history_docs"
    )
    
    # 解析文档内容
    try:
        if file.filename.endswith(".docx"):
            text_content = file_processor.parse_docx_content(file_content, start_from_page=5)
        elif file.filename.endswith(".doc"):
            text_content = file_processor.parse_doc_content(file_content, start_from_page=5)
        else:
            text_content = ""
    except Exception as e:
        # 如果解析失败，只保存文件，文本内容为空
        text_content = ""
    
    # 创建历史文档记录
    history_doc = HistoryDocument(
        filename=file.filename,
        file_path=file_path,
        text_content=text_content,
        file_size=file_size,
        uploaded_by=1  # 使用默认用户ID
    )
    
    db.add(history_doc)
    db.commit()
    db.refresh(history_doc)
    
    try:
        response_data = HistoryDocumentResponse.model_validate(history_doc)
    except AttributeError:
        response_data = HistoryDocumentResponse.from_orm(history_doc)
    
    return response_data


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
    
    return {"message": "文档已删除"}


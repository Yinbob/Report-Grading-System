"""
File management API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, selectinload
from pathlib import Path
from app.database import get_db
from app.models.teacher_document import TeacherDocument
from app.schemas.teacher_document import (
    TeacherDocumentResponse,
    TeacherDocumentListResponse,
    TeacherDocumentUpdate
)
from app.core.file_processor.processor import FileProcessor
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.services.teacher_document_upload import persist_teacher_document_row
from app.config import settings
from app.utils.common import normalize_upload_basename
from app.utils.logger import get_logger
from app.utils.path_validator import validate_file_path
from app.utils.exceptions import FileProcessingException
import json
import os

router = APIRouter(prefix="/api/files", tags=["files"])
logger = get_logger("files")


# ==================== 教师文件管理接口 ====================

@router.post("/teacher/upload", response_model=TeacherDocumentResponse)
async def upload_teacher_document(
    file: UploadFile = File(...),
    course_name: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """
    教师上传综述报告文件
    
    支持上传Word格式的综述报告文件，自动提取元数据和结构化内容
    """
    # 验证文件格式
    file_processor = FileProcessor()
    file_content = await file.read()
    is_valid, error_msg = file_processor.validate_file(file.filename, len(file_content))
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=error_msg
        )
    
    upload_fn = normalize_upload_basename(file.filename or "")
    metadata_extractor = MetadataExtractor()
    teacher_doc = await persist_teacher_document_row(
        db,
        file_content,
        upload_fn,
        course_name,
        uploaded_by=1,
        file_processor=file_processor,
        metadata_extractor=metadata_extractor,
    )
    
    # 构建响应
    response = TeacherDocumentResponse(
        id=teacher_doc.id,
        filename=teacher_doc.filename,
        file_path=teacher_doc.file_path,
        file_size=teacher_doc.file_size,
        title=teacher_doc.title,
        author=teacher_doc.author,
        page_count=teacher_doc.page_count,
        word_count=teacher_doc.word_count,
        course_name=teacher_doc.course_name,
        student_id=teacher_doc.student_id,
        student_name=teacher_doc.student_name,
        uploaded_by=teacher_doc.uploaded_by,
        metadata_json=teacher_doc.metadata_json,
        structured_content_json=teacher_doc.structured_content_json,
        created_at=teacher_doc.created_at,
        updated_at=teacher_doc.updated_at,
        uploader_name="教师"  # 默认值，已移除认证
    )
    
    logger.info(f"教师上传文件: {file.filename} (ID: {teacher_doc.id})")
    
    return response


@router.get("/teacher", response_model=TeacherDocumentListResponse)
async def get_teacher_documents(
    course_name: Optional[str] = Query(None, description="按课程名称筛选"),
    search: Optional[str] = Query(None, description="搜索关键词（文件名、标题、作者）"),
    db: Session = Depends(get_db),
    skip: int = Query(0, ge=0, description="跳过记录数"),
    limit: int = Query(100, ge=1, le=1000, description="返回记录数")
):
    """
    查询教师上传的综述报告文件列表
    
    支持按课程、关键词搜索筛选
    """
    query = db.query(TeacherDocument).options(
        selectinload(TeacherDocument.uploader)
    ).filter(
        TeacherDocument.uploaded_by == 1
    )
    
    # 按课程筛选
    if course_name:
        query = query.filter(TeacherDocument.course_name == course_name)
    
    # 关键词搜索
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            (TeacherDocument.filename.like(search_pattern)) |
            (TeacherDocument.title.like(search_pattern)) |
            (TeacherDocument.author.like(search_pattern)) |
            (TeacherDocument.student_name.like(search_pattern))
        )
    
    # 获取总数
    total = query.count()
    
    # 分页查询
    documents = query.order_by(TeacherDocument.created_at.desc()).offset(skip).limit(limit).all()
    
    # 构建响应
    response_documents = []
    for doc in documents:
        response_documents.append(TeacherDocumentResponse(
            id=doc.id,
            filename=doc.filename,
            file_path=doc.file_path,
            file_size=doc.file_size,
            title=doc.title,
            author=doc.author,
            page_count=doc.page_count,
            word_count=doc.word_count,
            course_name=doc.course_name,
            student_id=doc.student_id,
            student_name=doc.student_name,
            uploaded_by=doc.uploaded_by,
            metadata_json=doc.metadata_json,
            structured_content_json=doc.structured_content_json,
            created_at=doc.created_at,
            updated_at=doc.updated_at,
            uploader_name=doc.uploader.name if doc.uploader else None
        ))
    
    return TeacherDocumentListResponse(
        documents=response_documents,
        total=total
    )


@router.get("/teacher/{document_id}", response_model=TeacherDocumentResponse)
async def get_teacher_document(
    document_id: int,
    db: Session = Depends(get_db)
):
    """
    获取单个教师文档的详细信息
    """
    doc = db.query(TeacherDocument).options(
        selectinload(TeacherDocument.uploader)
    ).filter(
        TeacherDocument.id == document_id
    ).first()
    
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文档不存在"
        )
    
    # 检查权限：只能查看自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限访问此文档"
        )
    
    return TeacherDocumentResponse(
        id=doc.id,
        filename=doc.filename,
        file_path=doc.file_path,
        file_size=doc.file_size,
        title=doc.title,
        author=doc.author,
        page_count=doc.page_count,
        word_count=doc.word_count,
        course_name=doc.course_name,
        student_id=doc.student_id,
        student_name=doc.student_name,
        uploaded_by=doc.uploaded_by,
        metadata_json=doc.metadata_json,
        structured_content_json=doc.structured_content_json,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        uploader_name=doc.uploader.name if doc.uploader else None
    )


@router.put("/teacher/{document_id}", response_model=TeacherDocumentResponse)
async def update_teacher_document(
    document_id: int,
    update_data: TeacherDocumentUpdate,
    db: Session = Depends(get_db)
):
    """
    修改教师文档的元数据
    """
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文档不存在"
        )
    
    # 检查权限：只能修改自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限修改此文档"
        )
    
    # 更新基本字段
    update_dict = update_data.dict(exclude_unset=True, exclude={'custom_fields'})
    fn_raw = update_dict.pop("filename", None)
    if fn_raw is not None:
        fn = normalize_upload_basename(str(fn_raw)).strip()
        if fn:
            doc.filename = fn
    for key, value in update_dict.items():
        if value is not None:
            setattr(doc, key, value)
    
    # 更新自定义字段（存储在metadata_json中）
    if update_data.custom_fields:
        existing_metadata = {}
        if doc.metadata_json:
            try:
                existing_metadata = json.loads(doc.metadata_json)
            except json.JSONDecodeError:
                existing_metadata = {}
        
        existing_metadata.update(update_data.custom_fields)
        doc.metadata_json = json.dumps(existing_metadata, ensure_ascii=False)
    
    db.commit()
    db.refresh(doc)
    
    # 重新加载关联对象
    doc = db.query(TeacherDocument).options(
        selectinload(TeacherDocument.uploader)
    ).filter(TeacherDocument.id == document_id).first()
    
    logger.info(f"教师修改文档元数据: {doc.filename} (ID: {document_id})")
    
    return TeacherDocumentResponse(
        id=doc.id,
        filename=doc.filename,
        file_path=doc.file_path,
        file_size=doc.file_size,
        title=doc.title,
        author=doc.author,
        page_count=doc.page_count,
        word_count=doc.word_count,
        course_name=doc.course_name,
        student_id=doc.student_id,
        student_name=doc.student_name,
        uploaded_by=doc.uploaded_by,
        metadata_json=doc.metadata_json,
        structured_content_json=doc.structured_content_json,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        uploader_name=doc.uploader.name if doc.uploader else None
    )


@router.delete("/teacher/{document_id}")
async def delete_teacher_document(
    document_id: int,
    db: Session = Depends(get_db)
):
    """
    删除教师上传的文档
    
    删除文件及其数据库记录
    """
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文档不存在"
        )
    
    # 检查权限：只能删除自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限删除此文档"
        )
    
    try:
        safe_path = validate_file_path(doc.file_path)
    except FileProcessingException as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e.message)
        )
    file_path = safe_path
    filename = doc.filename
    
    # 删除文件
    if file_path.exists():
        try:
            file_path.unlink()
            logger.info(f"删除文件: {file_path}")
        except Exception as e:
            logger.warning(f"删除文件失败: {file_path}, 错误: {str(e)}", exc_info=True)
            # 即使文件删除失败，也继续删除数据库记录
    
    # 删除数据库记录
    db.delete(doc)
    db.commit()
    
    logger.info(f"教师删除文档: {filename} (ID: {document_id})")
    
    return {"message": "文档已成功删除"}


@router.get("/teacher/{document_id}/download")
async def download_teacher_document(
    document_id: int,
    db: Session = Depends(get_db)
):
    """
    下载教师上传的文档
    """
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文档不存在"
        )
    
    # 检查权限：只能下载自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限下载此文档"
        )
    
    try:
        safe_path = validate_file_path(doc.file_path)
    except FileProcessingException as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e.message)
        )
    if not safe_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文件不存在于服务器"
        )
    
    return FileResponse(
        path=str(safe_path),
        filename=doc.filename,
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )


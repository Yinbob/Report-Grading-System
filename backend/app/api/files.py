"""
File management API routes
"""
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, selectinload
from pathlib import Path
from app.database import get_db
from app.models.submission import SubmissionVersion
from app.models.teacher_document import TeacherDocument
from app.schemas.teacher_document import (
    TeacherDocumentResponse,
    TeacherDocumentListResponse,
    TeacherDocumentUpdate
)
from app.core.file_processor.processor import FileProcessor
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.config import settings
from app.utils.logger import get_logger
from app.utils.path_validator import validate_file_path
from app.utils.exceptions import FileProcessingException
import json
import os

router = APIRouter(prefix="/api/files", tags=["files"])
logger = get_logger("files")


@router.get("/submissions/{version_id}/download")
async def download_submission_file(
    version_id: int,
    db: Session = Depends(get_db)
):
    """Download submission file"""
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found"
        )
    
    submission = version.submission
    
    try:
        safe_path = validate_file_path(version.file_path)
    except FileProcessingException as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e.message)
        )
    if not safe_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found on server"
        )
    
    return FileResponse(
        path=str(safe_path),
        filename=version.file_name,
        media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    )


# ==================== 教师文件管理接口 ====================

@router.post("/teacher/upload", response_model=TeacherDocumentResponse)
async def upload_teacher_document(
    file: UploadFile = File(...),
    assignment_id: Optional[int] = None,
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
    
    # 如果指定了作业，验证作业是否存在
    if assignment_id:
        from app.models.assignment import Assignment
        
        assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
        if not assignment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="作业不存在"
            )
        
    # 保存文件
    import uuid
    from datetime import datetime
    safe_filename = f"teacher_doc_{1}_{uuid.uuid4().hex}_{file.filename}"
    file_path = await file_processor.save_file(
        file_content,
        safe_filename,
        f"teacher_documents/{1}"
    )
    
    # 提取元数据
    metadata_extractor = MetadataExtractor()
    try:
        # 从文件名提取元数据
        filename_metadata = metadata_extractor.extract_from_filename(file.filename)

        # 只使用文件名元数据
        metadata = filename_metadata
        
        # 提取结构化内容（不处理图片，加快上传速度）
        from app.models.grading import GradingRule
        grading_rules = db.query(GradingRule).filter(
            GradingRule.is_active == True
        ).all()
        expected_sections = [rule.section_type for rule in grading_rules] if grading_rules else None
        
        full_metadata = await metadata_extractor.extract_all_metadata(
            file_path,
            file.filename,
            expected_sections=expected_sections,
            process_images=False  # 上传时不处理图片，批改时再处理
        )
        
        # 提取结构化内容（同步方法，不需要await）
        try:
            structured_content = metadata_extractor.extract_full_structure(
                file_path,
                file.filename,
                expected_sections=expected_sections,
                save_assets=False  # 上传时不保存资源文件（参数保留但可能不被使用）
            )
        except Exception as e:
            logger.warning(f"提取结构化内容失败: {str(e)}", exc_info=True)
            structured_content = {}
        
    except Exception as e:
        logger.error(f"提取文件元数据失败: {str(e)}", exc_info=True)
        # 如果提取失败，使用基本元数据
        metadata = {}
        full_metadata = {
            'filename': file.filename,
            'word_count': 0,
            'page_count': 0,
            'sections': {}
        }
        structured_content = {}
    
    # 使用提取的元数据或传入的参数
    title = metadata.get('title') or metadata.get('assignment_title') or metadata.get('document_title')
    author = metadata.get('student_name') or metadata.get('author')
    student_id = metadata.get('student_id')
    student_name = metadata.get('student_name')
    extracted_course_name = metadata.get('course_name') or course_name
    
    # 创建文档记录
    teacher_doc = TeacherDocument(
        filename=file.filename,
        file_path=file_path,
        file_size=len(file_content),
        title=title,
        author=author,
        page_count=full_metadata.get('page_count', 0),
        word_count=full_metadata.get('word_count', 0),
        course_name=extracted_course_name,
        student_id=student_id,
        student_name=student_name,
        assignment_id=assignment_id,
        uploaded_by=1,
        metadata_json=json.dumps(metadata, ensure_ascii=False),
        structured_content_json=json.dumps(structured_content, ensure_ascii=False)
    )
    
    db.add(teacher_doc)
    db.commit()
    db.refresh(teacher_doc)
    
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
        assignment_id=teacher_doc.assignment_id,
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
    assignment_id: Optional[int] = Query(None, description="按作业ID筛选"),
    search: Optional[str] = Query(None, description="搜索关键词（文件名、标题、作者）"),
    db: Session = Depends(get_db),
    skip: int = Query(0, ge=0, description="跳过记录数"),
    limit: int = Query(100, ge=1, le=1000, description="返回记录数")
):
    """
    查询教师上传的综述报告文件列表
    
    支持按课程、作业、关键词搜索筛选
    """
    query = db.query(TeacherDocument).options(
        selectinload(TeacherDocument.uploader)
    ).filter(
        TeacherDocument.uploaded_by == 1
    )
    
    # 按课程筛选
    if course_name:
        query = query.filter(TeacherDocument.course_name == course_name)
    
    # 按作业筛选
    if assignment_id:
        query = query.filter(TeacherDocument.assignment_id == assignment_id)
    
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
            assignment_id=doc.assignment_id,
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
        assignment_id=doc.assignment_id,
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
        assignment_id=doc.assignment_id,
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


@router.delete("/submissions/{version_id}")
async def delete_submission_file(
    version_id: int,
    db: Session = Depends(get_db)
):
    """
    删除学生提交的文件（教师权限）
    
    注意：此操作会删除文件及其版本记录，请谨慎使用
    """
    version = db.query(SubmissionVersion).options(
        selectinload(SubmissionVersion.submission)
    ).filter(SubmissionVersion.id == version_id).first()
    
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="文件版本不存在"
        )
    
    submission = version.submission
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="提交记录不存在"
        )
    
    try:
        safe_path = validate_file_path(version.file_path)
    except FileProcessingException as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e.message)
        )
    file_path = safe_path
    filename = version.file_name
    
    # 删除文件
    if file_path.exists():
        try:
            file_path.unlink()
            logger.info(f"删除提交文件: {file_path}")
        except Exception as e:
            logger.warning(f"删除文件失败: {file_path}, 错误: {str(e)}", exc_info=True)
    
    # 检查是否还有其他版本
    other_versions = db.query(SubmissionVersion).filter(
        SubmissionVersion.submission_id == submission.id,
        SubmissionVersion.id != version_id
    ).count()
    
    # 如果这是最后一个版本，可能需要特殊处理
    if other_versions == 0:
        logger.warning(f"删除最后一个版本: submission_id={submission.id}, version_id={version_id}")
    
    # 删除版本记录
    db.delete(version)
    db.commit()
    
    logger.info(f"教师删除提交文件: {filename} (version_id: {version_id})")
    
    return {"message": "文件已成功删除"}


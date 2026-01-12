"""
Submission API routes
"""
import asyncio
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload
from datetime import datetime
from app.database import get_db
from app.models.assignment import Assignment
from app.models.submission import Submission, SubmissionVersion
from app.models.grading import BatchGradingResult
# 已删除 ClassStudent, AssignmentClass 相关导入
from app.schemas.submission import SubmissionResponse, SubmissionVersionResponse, MetadataUpdate
from app.core.file_processor.processor import FileProcessor
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.core.workflow.manager import WorkflowManager
from app.core.similarity.service import SimilarityService
from app.utils.logger import get_logger
import json

router = APIRouter(prefix="/api/submissions", tags=["submissions"])
logger = get_logger("submissions")

# 使用信号量限制并发数，而不是完全串行（提升性能）
_batch_upload_semaphore = asyncio.Semaphore(3)  # 最多3个并发处理


@router.post("/assignments/{assignment_id}/submit", response_model=SubmissionResponse)
async def submit_assignment(
    assignment_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db)
):
    """Submit assignment - 已移除学生验证"""
    try:
        logger.info(f"收到文件上传请求 - 作业ID: {assignment_id}, 文件名: {file.filename}")
        
        # Check assignment exists
        assignment = db.query(Assignment).filter(Assignment.id == assignment_id).first()
        if not assignment:
            logger.warning(f"作业不存在 - 作业ID: {assignment_id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Assignment not found"
            )
        
        # Validate file
        if not file.filename:
            logger.warning(f"文件名为空 - 作业ID: {assignment_id}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="文件名为空，请确保选择了有效的文件"
            )
        
        file_processor = FileProcessor()
        file_content = await file.read()
        file_size = len(file_content)
        logger.info(f"文件大小: {file_size} 字节 ({file_size / 1024 / 1024:.2f} MB), 文件名: {file.filename}")
        
        is_valid, error_msg = file_processor.validate_file(file.filename, file_size)
        if not is_valid:
            logger.warning(f"文件验证失败 - 文件名: {file.filename}, 文件大小: {file_size}, 错误: {error_msg}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_msg
            )
        
        # Get or create submission
        submission = db.query(Submission).filter(
            Submission.assignment_id == assignment_id,
            Submission.student_id == 1
        ).first()
        
        if not submission:
            submission = Submission(
                assignment_id=assignment_id,
                student_id=1
            )
            db.add(submission)
            db.commit()
            db.refresh(submission)
        
        # Create new version
        new_version = submission.current_version + 1
        file_path = await file_processor.save_file(
            file_content,
            f"submission_{submission.id}_v{new_version}.docx",
            f"submissions/{assignment_id}/{1}"
        )
        
        # Extract metadata
        # 从评分规则中获取期望的章节类型列表
        from app.models.grading import GradingRule
        grading_rules = db.query(GradingRule).filter(
            GradingRule.is_active == True,
            GradingRule.course_name == assignment.course_name
        ).all()
        expected_sections = [rule.section_type for rule in grading_rules] if grading_rules else None
        
        metadata_extractor = MetadataExtractor()
        metadata = await metadata_extractor.extract_all_metadata(
            file_path, 
            file.filename, 
            expected_sections=expected_sections,
            process_images=False  # 提交时不需要处理图片，批改时再处理
        )
        import json
        metadata_json = json.dumps(metadata, ensure_ascii=False)
        
        # Create version record
        version = SubmissionVersion(
            submission_id=submission.id,
            version=new_version,
            file_path=file_path,
            file_name=file.filename,
            file_size=len(file_content),
            metadata_json=metadata_json
        )
        db.add(version)
        
        submission.current_version = new_version
        
        # Update workflow
        workflow = WorkflowManager(db)
        workflow.submit_assignment(submission)
        
        # Run similarity check in background (optional, can be disabled)
        # Only check against other submissions in the same assignment
        try:
            similarity_service = SimilarityService(db)
            similarity_result = similarity_service.check_submission_similarity(
                version.id,
                check_scope="assignment"
            )
            version.similarity_check_json = json.dumps(similarity_result, ensure_ascii=False)
            db.commit()
        except Exception as e:
            # Don't fail submission if similarity check fails
            logger.warning(
                f"查重检查失败 - 提交ID: {submission.id}",
                extra={"submission_id": submission.id},
                exc_info=True
            )
        
        logger.info(f"文件上传成功 - 提交ID: {submission.id}, 版本: {new_version}")
        return submission
    
    except HTTPException:
        # 重新抛出HTTP异常
        raise
    except Exception as e:
        logger.error(
            f"文件上传失败 - 作业ID: {assignment_id}, 文件名: {file.filename if file else 'unknown'}",
            extra={"assignment_id": assignment_id, "filename": file.filename if file else None},
            exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文件上传失败: {str(e)}"
        )


class BatchUploadResponse(BaseModel):
    """批量上传响应"""
    success_count: int
    error_count: int
    results: List[Dict[str, Any]]
    
    class Config:
        arbitrary_types_allowed = True


@router.post("/batch-upload", response_model=BatchUploadResponse)
async def batch_upload_submissions(
    files: List[UploadFile] = File(...),
    course_name: Optional[str] = Form(None),
    auto_grade: bool = Form(True),  # 是否立即批改，默认为True
    db: Session = Depends(get_db)
):
    """
    批量上传报告文件
    
    如果 auto_grade=True，上传后立即进行批改
    如果 auto_grade=False，只上传文件，不进行批改
    """
    if not files or len(files) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件"
        )
    
    file_processor = FileProcessor()
    metadata_extractor = MetadataExtractor()
    
    # 从评分规则中获取期望的章节类型列表
    from app.models.grading import GradingRule
    if course_name:
        grading_rules = db.query(GradingRule).filter(
            GradingRule.is_active == True,
            GradingRule.course_name == course_name
        ).all()
    else:
        grading_rules = db.query(GradingRule).filter(
            GradingRule.is_active == True
        ).all()
    expected_sections = [rule.section_type for rule in grading_rules] if grading_rules else None
    
    # 初始化批改器
    from app.core.auto_grading.grader import AutoGrader
    grader = AutoGrader(db, user_id=1)
    
    results = []
    success_count = 0
    error_count = 0
    
    import tempfile
    import os
    
    # 使用信号量限制并发数，避免并发过高导致429错误，同时提升性能
    async with _batch_upload_semaphore:
        for file in files:
            result = {
                "filename": file.filename,
                "success": False,
                "message": "",
                "grading_result": None
            }
            
            temp_file_path = None
            try:
                # 读取文件内容
                file_content = await file.read()
                file_size = len(file_content)
                
                # 验证文件大小
                if file_size > 10 * 1024 * 1024:  # 10MB
                    result["message"] = "文件大小超过10MB"
                    error_count += 1
                    results.append(result)
                    continue
                
                # 从文件名提取学生信息（仅用于显示，不创建账号）
                filename_metadata = metadata_extractor.extract_from_filename(file.filename)
                student_name = filename_metadata.get('student_name', '未知学生')
                extracted_course_name = filename_metadata.get('course_name') or course_name or '未知课程'
                
                # 保存到临时文件（处理文件名中的路径分隔符）
                import re
                # 清理文件名，移除路径分隔符和其他非法字符
                safe_filename = re.sub(r'[<>:"/\\|?*]', '_', file.filename)
                # 如果文件名包含路径，只取最后一部分
                if '/' in safe_filename or '\\' in safe_filename:
                    safe_filename = os.path.basename(safe_filename)
                
                temp_dir = tempfile.gettempdir()
                temp_file_path = os.path.join(temp_dir, f"batch_upload_{1}_{safe_filename}")
                with open(temp_file_path, 'wb') as f:
                    f.write(file_content)
                
                # 保存文件（用于后续查看和手动批改）
                import uuid
                from datetime import datetime
                safe_filename = f"batch_{1}_{uuid.uuid4().hex}_{file.filename}"
                saved_file_path = await file_processor.save_file(
                    file_content,
                    safe_filename,
                    f"batch_grading/{1}"
                )
                
                # 提取元数据
                import json
                metadata = await metadata_extractor.extract_all_metadata(
                    temp_file_path,
                    file.filename,
                    expected_sections=expected_sections,
                    process_images=False
                )
                
                grading_result = None
                if auto_grade:
                    # 进行批改
                    grading_result = await grader.grade_submission(
                        submission_id=0,  # 不使用submission_id
                        file_path=temp_file_path,
                        filename=file.filename,
                        student_name=student_name,
                        course_name=extracted_course_name
                    )
                
                # 保存批改结果到数据库
                batch_result = BatchGradingResult(
                    filename=file.filename,
                    file_path=saved_file_path,
                    file_size=file_size,
                    student_name=student_name,
                    student_id=filename_metadata.get('student_id'),
                    course_name=extracted_course_name,
                    grader_id=1,
                    total_score=grading_result.get('total_score', 0.0) if grading_result else 0.0,
                    overall_comment=None,  # 初始为空，手动批改时可填写
                    ai_analysis_json=json.dumps(grading_result.get('ai_analysis', {}), ensure_ascii=False) if grading_result else None,
                    improvement_suggestions=grading_result.get('improvement_suggestions') if grading_result else None,
                    confidence_score=grading_result.get('confidence_score') if grading_result else None,
                    metadata_json=json.dumps(metadata, ensure_ascii=False)
                )
                db.add(batch_result)
                db.commit()
                db.refresh(batch_result)
                
                result["success"] = True
                result["message"] = "批改完成" if auto_grade else "上传完成"
                result["grading_result"] = grading_result
                result["batch_result_id"] = batch_result.id  # 返回ID，用于后续查看和编辑
                success_count += 1
                
            except Exception as e:
                logger.error(f"处理文件失败: {file.filename}", exc_info=True)
                result["message"] = f"批改失败: {str(e)}"
                error_count += 1
            
            finally:
                # 清理临时文件
                if temp_file_path and os.path.exists(temp_file_path):
                    try:
                        os.remove(temp_file_path)
                    except Exception as e:
                        logger.warning(f"删除临时文件失败: {temp_file_path}", exc_info=True)
                
                results.append(result)
    
    return BatchUploadResponse(
        success_count=success_count,
        error_count=error_count,
        results=results
    )


@router.get("/{submission_id}", response_model=SubmissionResponse)
async def get_submission(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get submission details"""
    submission = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.assignment),
        selectinload(Submission.grading_result)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # Check access
    # 已移除访问控制
    
    return submission


@router.get("/{submission_id}/versions", response_model=List[SubmissionVersionResponse])
async def get_submission_versions(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get submission version history"""
    submission = db.query(Submission).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # Check access
    # 已移除访问控制
    
    return submission.versions


@router.get("", response_model=List[SubmissionResponse])
async def get_submissions(
    assignment_id: Optional[int] = None,
    student_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """Get submissions list"""
    query = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.assignment),
        selectinload(Submission.grading_result)
    )
    
    # 已移除角色检查，支持按 student_id 过滤
    if student_id:
        query = query.filter(Submission.student_id == student_id)
    
    if assignment_id:
        query = query.filter(Submission.assignment_id == assignment_id)
    
    submissions = query.all()
    
    return submissions


@router.put("/versions/{version_id}/metadata", response_model=SubmissionVersionResponse)
async def update_version_metadata(
    version_id: int,
    metadata_update: MetadataUpdate,
    db: Session = Depends(get_db)
):
    """Update metadata for a submission version (teacher only)"""
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found"
        )
    
    # Check if teacher has access to this submission
    submission = version.submission
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # 已删除班级功能，不再进行权限检查
    
    # Load existing metadata
    import json
    existing_metadata = {}
    if version.metadata_json:
        try:
            existing_metadata = json.loads(version.metadata_json)
        except json.JSONDecodeError:
            existing_metadata = {}
    
    # Update metadata fields
    update_dict = metadata_update.dict(exclude_unset=True, exclude={'custom_fields'})
    for key, value in update_dict.items():
        if value is not None:
            existing_metadata[key] = value
    
    # Add custom fields if provided
    if metadata_update.custom_fields:
        existing_metadata.update(metadata_update.custom_fields)
    
    # Save updated metadata
    version.metadata_json = json.dumps(existing_metadata, ensure_ascii=False)
    db.commit()
    db.refresh(version)
    
    return version


@router.get("/versions/{version_id}/metadata")
async def get_version_metadata(
    version_id: int,
    db: Session = Depends(get_db)
):
    """Get metadata for a submission version"""
    version = db.query(SubmissionVersion).filter(SubmissionVersion.id == version_id).first()
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission version not found"
        )
    
    submission = version.submission
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # 已删除班级功能，不再进行权限检查
    
    import json
    metadata = {}
    if version.metadata_json:
        try:
            metadata = json.loads(version.metadata_json)
        except json.JSONDecodeError:
            metadata = {}
    
    return metadata


"""
Submission API routes
"""
import asyncio
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form, BackgroundTasks
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload
from datetime import datetime
from app.database import get_db
from app.models.assignment import Assignment
from app.models.submission import Submission, SubmissionVersion
from app.models.grading import BatchGradingResult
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
            file.filename,  # 使用原始文件名，save_file 会自动转换 .doc 为 .docx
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
    batch_task_id: Optional[int] = None  # 批量批改任务ID，如果有自动批改的话

    class Config:
        arbitrary_types_allowed = True


@router.post("/batch-upload", response_model=BatchUploadResponse)
async def batch_upload_submissions(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    course_name: Optional[str] = Form(None),
    auto_grade: bool = Form(False),  # 默认为False，先上传，后续单独批改
    db: Session = Depends(get_db)
):
    """
    批量上传报告文件

    现在分离为两阶段：
    1. 先全部上传完成，保存到数据库
    2. 如果 auto_grade=True，创建批量批改任务在后台进行批改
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

    results = []
    success_count = 0
    error_count = 0
    uploaded_batch_result_ids = []  # 保存上传成功的批改结果ID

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

                # 提取元数据（使用转换后的文件）
                import json
                metadata = await metadata_extractor.extract_all_metadata(
                    saved_file_path,  # 使用转换后的 .docx 文件
                    file.filename,
                    expected_sections=expected_sections,
                    process_images=False
                )

                # 保存批改结果到数据库（初始状态为未批改）
                batch_result = BatchGradingResult(
                    filename=file.filename,
                    file_path=saved_file_path,
                    file_size=file_size,
                    student_name=student_name,
                    student_id=filename_metadata.get('student_id'),
                    course_name=extracted_course_name,
                    grader_id=1,
                    total_score=0.0,  # 初始为0
                    overall_comment=None,
                    ai_analysis_json=None,  # 初始为空
                    improvement_suggestions=None,  # 初始为空
                    confidence_score=None,  # 初始为空
                    metadata_json=json.dumps(metadata, ensure_ascii=False)
                )
                db.add(batch_result)
                db.commit()
                db.refresh(batch_result)

                result["success"] = True
                result["message"] = "上传完成"
                result["batch_result_id"] = batch_result.id
                success_count += 1
                uploaded_batch_result_ids.append(batch_result.id)

            except Exception as e:
                logger.error(f"处理文件失败: {file.filename}", exc_info=True)
                result["message"] = f"上传失败: {str(e)}"
                error_count += 1

            finally:
                # 清理临时文件
                if temp_file_path and os.path.exists(temp_file_path):
                    try:
                        os.remove(temp_file_path)
                    except Exception as e:
                        logger.warning(f"删除临时文件失败: {temp_file_path}", exc_info=True)

                results.append(result)

    # 如果设置了自动批改且有上传成功的文件，创建批量批改任务
    batch_task_id = None
    if auto_grade and uploaded_batch_result_ids:
        from app.models.batch_task import BatchGradingTask, BatchTaskStatus
        import json as json_module
        from datetime import datetime

        # 创建批量批改任务
        batch_task = BatchGradingTask(
            user_id=1,
            task_type="batch_upload_auto_grade",
            total_count=len(uploaded_batch_result_ids),
            completed_count=0,
            failed_count=0,
            status=BatchTaskStatus.PENDING,
            submission_ids_json=json_module.dumps(uploaded_batch_result_ids, ensure_ascii=False),  # 这里存储的是batch_result_ids
            failed_submission_ids_json=json_module.dumps([], ensure_ascii=False)
        )
        db.add(batch_task)
        db.commit()
        db.refresh(batch_task)
        batch_task_id = batch_task.id

        # 在后台启动批量批改任务
        async def run_batch_grading_task():
            from app.database import SessionLocal
            from app.core.auto_grading.grader import AutoGrader
            background_db = SessionLocal()
            try:
                # 更新任务状态为运行中
                task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
                if not task:
                    return
                task.status = BatchTaskStatus.RUNNING
                background_db.commit()

                grader = AutoGrader(background_db, user_id=1)

                # 处理每个批改结果
                for batch_result_id in uploaded_batch_result_ids:
                    try:
                        batch_result = background_db.query(BatchGradingResult).filter(
                            BatchGradingResult.id == batch_result_id
                        ).first()

                        if not batch_result:
                            task.failed_count += 1
                            continue

                        # 进行批改
                        grading_result = await grader.grade_submission(
                            submission_id=0,
                            file_path=batch_result.file_path,
                            filename=batch_result.filename,
                            student_name=batch_result.student_name or "未知学生",
                            course_name=batch_result.course_name or "未知课程"
                        )

                        # 更新批改结果
                        batch_result.total_score = grading_result.get('total_score', 0.0)
                        batch_result.ai_analysis_json = json_module.dumps(grading_result.get('ai_analysis', {}), ensure_ascii=False)
                        batch_result.improvement_suggestions = grading_result.get('improvement_suggestions')
                        batch_result.confidence_score = grading_result.get('confidence_score')

                        task.completed_count += 1
                        background_db.commit()

                        logger.info(f"批量批改完成: {batch_result.filename} (ID: {batch_result_id}), 总分: {batch_result.total_score}")

                    except Exception as e:
                        logger.error(f"批量批改失败: {batch_result_id}", exc_info=True)
                        task.failed_count += 1
                        background_db.rollback()

                # 更新任务状态为完成
                task.status = BatchTaskStatus.COMPLETED
                task.completed_at = datetime.utcnow()
                background_db.commit()

            except Exception as e:
                logger.error(f"批量批改任务失败 - 任务ID: {batch_task.id}", exc_info=True)
                if 'task' in locals():
                    task.status = BatchTaskStatus.FAILED
                    background_db.commit()
            finally:
                background_db.close()

        background_tasks.add_task(run_batch_grading_task)

    return BatchUploadResponse(
        success_count=success_count,
        error_count=error_count,
        results=results,
        batch_task_id=batch_task_id  # 返回批量任务ID，用于前端查询进度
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
    
    submission = version.submission
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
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
    
    import json
    metadata = {}
    if version.metadata_json:
        try:
            metadata = json.loads(version.metadata_json)
        except json.JSONDecodeError:
            metadata = {}
    
    return metadata


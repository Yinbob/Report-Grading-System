"""
Grading API routes
"""
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy import func
from app.database import get_db
from app.models.submission import Submission
from app.models.grading import GradingResult, GradingRule, BatchGradingResult
from app.models.batch_task import BatchGradingTask, BatchTaskStatus
from app.models.teacher_document import TeacherDocument
from app.schemas.grading import GradingResultResponse, ManualGradingRequest, BatchGradingResultResponse
from app.core.auto_grading.grader import AutoGrader
from app.core.workflow.manager import WorkflowManager
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/grading", tags=["grading"])
logger = get_logger("grading")


def mark_stale_batch_tasks(db: Session, older_than_minutes: int = 30) -> int:
    """将超过指定分钟数未更新的 RUNNING 批改任务标记为 FAILED，返回处理数量。"""
    threshold = datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)
    tasks = db.query(BatchGradingTask).filter(BatchGradingTask.status == BatchTaskStatus.RUNNING).all()
    count = 0
    for task in tasks:
        last = task.updated_at or task.created_at
        if last is None:
            continue
        if getattr(last, "tzinfo", None) is None:
            last = last.replace(tzinfo=timezone.utc)
        if last < threshold:
            task.status = BatchTaskStatus.FAILED
            task.error_message = (task.error_message or "") + "; 超时未更新，已自动标记为失败"
            count += 1
    if count:
        db.commit()
    return count


@router.get("/todo", response_model=List[dict])
async def get_todo_list(
    assignment_id: Optional[int] = None,
    status_filter: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Get list of submissions to grade"""
    
    query = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.assignment),
        selectinload(Submission.grading_result)
    )
    
    if assignment_id:
        query = query.filter(Submission.assignment_id == assignment_id)
    
    if status_filter:
        from app.models.submission import SubmissionStatus
        query = query.filter(Submission.status == SubmissionStatus[status_filter.upper()])
    else:
        from app.models.submission import SubmissionStatus
        query = query.filter(Submission.status.in_([
            SubmissionStatus.SUBMITTED,
            SubmissionStatus.NEED_REVISION
        ]))
    
    submissions = query.all()
    
    # Format response
    result = []
    for submission in submissions:
        latest_version = submission.versions[-1] if submission.versions and len(submission.versions) > 0 else None
        
        result.append({
            "id": submission.id,
            "assignment_id": submission.assignment_id,
            "assignment_title": submission.assignment.title if submission.assignment else "N/A",
            "student_id": submission.student_id,
            "student_name": "N/A",
            "student_number": "N/A",
            "class_name": "N/A",
            "status": submission.status.value,
            "version": submission.current_version,
            "submitted_at": latest_version.submitted_at if latest_version else None,
            "has_grading": submission.grading_result is not None
        })
    
    return result


@router.post("/submissions/{submission_id}/auto-grade")
async def auto_grade_submission(
    submission_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Trigger automatic grading for a submission"""
    submission = db.query(Submission).options(
        selectinload(Submission.versions),
        selectinload(Submission.assignment)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    if not submission.versions or len(submission.versions) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No submission versions found"
        )
    
    latest_version = submission.versions[-1]
    
    # Start workflow
    workflow = WorkflowManager(db)
    grading_result = workflow.start_grading(submission, 1)  # 使用默认用户ID
    
    # 在主会话中获取ID，避免在后台任务中访问已分离的对象
    submission_id = submission.id
    grading_result_id = grading_result.id
    latest_version_file_path = latest_version.file_path
    latest_version_file_name = latest_version.file_name
    student_name = "学生"
    course_name = submission.assignment.course_name
    grader_user_id = 1  # 使用默认用户ID
    
    # Run auto grading in background
    async def run_auto_grading():
        # Create new database session for background task
        from app.database import SessionLocal
        background_db = SessionLocal()
        try:
            # Re-query objects in the new session using IDs
            background_submission = background_db.query(Submission).filter(Submission.id == submission_id).first()
            background_grading_result = background_db.query(GradingResult).filter(GradingResult.id == grading_result_id).first()
            
            if not background_submission or not background_grading_result:
                return
            
            # Get latest version
            background_latest_version = background_submission.versions[-1] if background_submission.versions else None
            if not background_latest_version:
                return
            
            auto_grader = AutoGrader(background_db, user_id=grader_user_id)  # 使用在主会话中获取的用户ID
            try:
                ai_result = await auto_grader.grade_submission(
                    submission_id=background_submission.id,
                    file_path=latest_version_file_path,  # 使用在主会话中获取的值
                    filename=latest_version_file_name,  # 使用在主会话中获取的值
                    student_name=student_name,  # 使用在主会话中获取的值
                    course_name=course_name  # 使用在主会话中获取的值
                )
                
                # Update grading result
                background_workflow = WorkflowManager(background_db)
                background_workflow.complete_auto_grading(background_grading_result, ai_result)
            except Exception as e:
                # Log error and update grading result with error message
                import traceback
                error_message = str(e)
                error_trace = traceback.format_exc()
                logger.error(
                    f"自动批改失败 - 提交ID: {background_submission.id}",
                    extra={"submission_id": background_submission.id, "error": error_message},
                    exc_info=True
                )
                
                # Update grading result with error
                background_grading_result.total_score = 0
                background_grading_result.improvement_suggestions = f"自动批改失败: {error_message}"
                background_grading_result.confidence_score = 0.0
                import json
                background_grading_result.ai_analysis_json = json.dumps({
                    "error": error_message,
                    "traceback": error_trace
                }, ensure_ascii=False)
                
                # Record error in history
                from app.models.grading import GradingHistory
                history = GradingHistory(
                    grading_result_id=background_grading_result.id,
                    action="auto_grade_error",
                    comment=f"自动批改失败: {error_message}"
                )
                background_db.add(history)
                background_db.commit()
        finally:
            background_db.close()
    
    background_tasks.add_task(run_auto_grading)
    
    return {"message": "Auto grading started", "grading_result_id": grading_result.id}


@router.post("/teacher-documents/{document_id}/auto-grade")
async def auto_grade_teacher_document(
    document_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """对教师上传的文档进行自动批改"""
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found"
        )
    
    # 检查权限：只能批改自己上传的文档
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限批改此文档"
        )
    
    # 在后台任务中执行批改（支持重复批改）
    async def run_auto_grading():
        from app.database import SessionLocal
        background_db = SessionLocal()
        try:
            background_doc = background_db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
            if not background_doc:
                return
            
            background_grader = AutoGrader(background_db, user_id=1)
            try:
                ai_result = await background_grader.grade_submission(
                    submission_id=0,  # 不关联submission
                    file_path=background_doc.file_path,
                    filename=background_doc.filename,
                    student_name=background_doc.student_name or background_doc.author or "学生",
                    course_name=background_doc.course_name or "课程"
                )
                
                # 将批改结果保存到文档的metadata中（重复批改会覆盖之前的结果）
                import json
                if background_doc.metadata_json:
                    metadata = json.loads(background_doc.metadata_json)
                else:
                    metadata = {}
                
                # 保存旧结果到历史记录（如果有）
                old_result = metadata.get('grading_result')
                if old_result:
                    if 'grading_history' not in metadata:
                        metadata['grading_history'] = []
                    metadata['grading_history'].append({
                        'timestamp': metadata.get('last_grading_time'),
                        'result': old_result
                    })
                
                # 更新批改结果
                from datetime import datetime
                metadata['grading_result'] = ai_result
                metadata['last_grading_time'] = datetime.now().isoformat()
                background_doc.metadata_json = json.dumps(metadata, ensure_ascii=False)
                background_db.commit()
                
                logger.info(f"教师文档批改完成 - 文档ID: {document_id}, 总分: {ai_result.get('total_score', 0)}")
            except Exception as e:
                error_message = str(e)
                logger.error(
                    f"教师文档自动批改失败 - 文档ID: {document_id}",
                    extra={"error": error_message},
                    exc_info=True
                )
        finally:
            background_db.close()
    
    background_tasks.add_task(run_auto_grading)
    
    return {"message": "自动批改已开始", "document_id": document_id}


@router.get("/teacher-documents/{document_id}/result")
async def get_teacher_document_grading_result(
    document_id: int,
    db: Session = Depends(get_db)
):
    """获取教师文档的批改结果"""
    doc = db.query(TeacherDocument).filter(TeacherDocument.id == document_id).first()
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found"
        )
    
    # 检查权限
    if doc.uploaded_by != 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="您没有权限访问此文档"
        )
    
    import json
    grading_result = None
    if doc.metadata_json:
        try:
            metadata = json.loads(doc.metadata_json)
            grading_result = metadata.get('grading_result')
        except json.JSONDecodeError as e:
            logger.debug(f"metadata_json 解析失败 doc_id={doc.id}: {e}")
    
    return {
        "document_id": doc.id,
        "grading_result": grading_result,
        "document": {
            "id": doc.id,
            "filename": doc.filename,
            "title": doc.title,
            "author": doc.author,
            "student_name": doc.student_name,
            "course_name": doc.course_name
        }
    }


@router.post("/batch-auto-grade")
async def batch_auto_grade(
    submission_ids: List[int],
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """Batch auto grade multiple submissions with progress tracking"""
    # 在主会话中获取用户ID，避免在后台任务中访问已分离的对象
    grader_user_id = 1
    import json
    from datetime import datetime
    
    if not submission_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No submission IDs provided"
        )
    
    # Create batch task record
    batch_task = BatchGradingTask(
        user_id=1,
        task_type="batch_auto_grade",
        total_count=len(submission_ids),
        completed_count=0,
        failed_count=0,
        status=BatchTaskStatus.PENDING,
        submission_ids_json=json.dumps(submission_ids, ensure_ascii=False),
        failed_submission_ids_json=json.dumps([], ensure_ascii=False)
    )
    db.add(batch_task)
    db.commit()
    db.refresh(batch_task)
    
    # Run batch grading in background
    async def run_batch_grading():
        from app.database import SessionLocal
        background_db = SessionLocal()
        failed_ids = []
        
        try:
            # Update task status to running
            task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
            if not task:
                return
            
            task.status = BatchTaskStatus.RUNNING
            background_db.commit()
            
            # Process each submission
            for idx, submission_id in enumerate(submission_ids):
                try:
                    submission = background_db.query(Submission).options(
                        selectinload(Submission.versions),
                        selectinload(Submission.assignment)
                    ).filter(Submission.id == submission_id).first()
                    
                    if not submission:
                        failed_ids.append(submission_id)
                        task.failed_count += 1
                        continue
                    
                    if not submission.versions or len(submission.versions) == 0:
                        failed_ids.append(submission_id)
                        task.failed_count += 1
                        continue
                    
                    latest_version = submission.versions[-1]
                    
                    # Start workflow
                    workflow = WorkflowManager(background_db)
                    grading_result = workflow.start_grading(submission, grader_user_id)  # 使用在主会话中获取的用户ID
                    
                    # Run auto grading
                    auto_grader = AutoGrader(background_db, user_id=grader_user_id)  # 使用在主会话中获取的用户ID
                    try:
                        ai_result = await auto_grader.grade_submission(
                            submission_id=submission.id,
                            file_path=latest_version.file_path,
                            filename=latest_version.file_name,
                            student_name="学生",
                            course_name=submission.assignment.course_name
                        )
                        
                        # Update grading result
                        workflow.complete_auto_grading(grading_result, ai_result)
                        task.completed_count += 1
                    except Exception as e:
                        # Record error
                        import traceback
                        error_message = str(e)
                        error_trace = traceback.format_exc()
                        logger.error(
                            f"批量批改失败 - 提交ID: {submission.id}",
                            extra={"submission_id": submission.id, "error": error_message},
                            exc_info=True
                        )
                        
                        grading_result.total_score = 0
                        grading_result.improvement_suggestions = f"自动批改失败: {error_message}"
                        grading_result.confidence_score = 0.0
                        import json as json_module
                        grading_result.ai_analysis_json = json_module.dumps({
                            "error": error_message,
                            "traceback": error_trace
                        }, ensure_ascii=False)
                        
                        from app.models.grading import GradingHistory
                        history = GradingHistory(
                            grading_result_id=grading_result.id,
                            action="auto_grade_error",
                            comment=f"自动批改失败: {error_message}"
                        )
                        background_db.add(history)
                        
                        failed_ids.append(submission_id)
                        task.failed_count += 1
                    
                    # Update progress after each submission
                    task.failed_submission_ids_json = json.dumps(failed_ids, ensure_ascii=False)
                    background_db.commit()
                    
                except Exception as e:
                    import traceback
                    logger.error(
                        f"处理提交时出错 - 提交ID: {submission_id}",
                        extra={"submission_id": submission_id, "error": str(e)},
                        exc_info=True
                    )
                    failed_ids.append(submission_id)
                    task.failed_count += 1
                    task.failed_submission_ids_json = json.dumps(failed_ids, ensure_ascii=False)
                    background_db.commit()
            
            # Update task status to completed
            task.status = BatchTaskStatus.COMPLETED
            task.completed_at = datetime.utcnow()
            task.failed_submission_ids_json = json.dumps(failed_ids, ensure_ascii=False)
            background_db.commit()
            
        except Exception as e:
            import traceback
            error_message = str(e)
            error_trace = traceback.format_exc()
            logger.error(
                f"批量批改任务失败 - 任务ID: {batch_task.id}",
                extra={"task_id": batch_task.id, "error": error_message},
                exc_info=True
            )
            
            task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
            if task:
                task.status = BatchTaskStatus.FAILED
                task.error_message = error_message
                task.completed_at = datetime.utcnow()
                background_db.commit()
        finally:
            background_db.close()
    
    background_tasks.add_task(run_batch_grading)
    
    return {
        "message": f"Started batch auto grading for {len(submission_ids)} submissions",
        "task_id": batch_task.id,
        "total_count": batch_task.total_count
    }


@router.get("/submissions/{submission_id}/ai-result")
async def get_ai_result(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get AI grading result"""
    submission = db.query(Submission).options(
        selectinload(Submission.grading_result)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    grading_result = submission.grading_result
    if not grading_result or not grading_result.ai_analysis_json:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI result not found"
        )
    
    import json
    ai_analysis = json.loads(grading_result.ai_analysis_json)
    
    return {
        "grading_result_id": grading_result.id,
        "ai_analysis": ai_analysis,
        "confidence_score": grading_result.confidence_score
    }


@router.get("/submissions/{submission_id}/rules")
async def get_submission_grading_rules(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get grading rules for a submission"""
    from app.schemas.grading import GradingRuleResponse
    
    submission = db.query(Submission).options(
        selectinload(Submission.assignment)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # Get active grading rules (所有启用的规则，不区分课程)
    rules = db.query(GradingRule).filter(
        GradingRule.is_active == True
    ).order_by(GradingRule.priority.desc()).all()
    
    return [GradingRuleResponse.model_validate(rule) for rule in rules]


@router.post("/submissions/{submission_id}/manual-grade", response_model=GradingResultResponse)
async def manual_grade(
    submission_id: int,
    grading_data: ManualGradingRequest,
    db: Session = Depends(get_db)
):
    """Manual grading or adjustment - supports dynamic rules"""
    submission = db.query(Submission).options(
        selectinload(Submission.grading_result)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    # Get or create grading result
    grading_result = submission.grading_result
    if not grading_result:
        workflow = WorkflowManager(db)
        grading_result = workflow.start_grading(submission, 1)
    
    # Manual adjust
    workflow = WorkflowManager(db)
    workflow.manual_adjust(
        grading_result,
        grading_data.scores,
        grading_data.overall_comment
    )
    
    return grading_result


@router.get("/submissions/{submission_id}/result", response_model=GradingResultResponse)
async def get_grading_result(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """Get grading result"""
    submission = db.query(Submission).options(
        selectinload(Submission.grading_result)
    ).filter(Submission.id == submission_id).first()
    if not submission:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission not found"
        )
    
    grading_result = submission.grading_result
    if not grading_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grading result not found"
        )
    
    return grading_result


@router.get("/submissions/{submission_id}/export-pdf")
async def export_grading_pdf(
    submission_id: int,
    db: Session = Depends(get_db)
):
    """导出批改报告为PDF"""
    from fastapi.responses import FileResponse
    from pathlib import Path
    from app.core.pdf_generator.generator import PDFReportGenerator
    from app.config import settings
    import tempfile
    import os
    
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
    
    grading_result = submission.grading_result
    if not grading_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Grading result not found"
        )
    
    # 准备数据
    import json
    try:
        ai_analysis = json.loads(grading_result.ai_analysis_json) if grading_result.ai_analysis_json else {}
    except json.JSONDecodeError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"批改结果数据损坏，无法导出PDF: {str(e)}"
        )
    ai_sections = ai_analysis.get('sections', {})

    # 优先使用manual_scores_json（动态评分），如果没有则使用旧的固定字段
    detailed_scores = {}

    if grading_result.manual_scores_json:
        # 使用动态评分规则
        try:
            manual_scores = json.loads(grading_result.manual_scores_json)
            for section_type, score_data in manual_scores.items():
                if isinstance(score_data, dict):
                    score = score_data.get('score', 0)
                    teacher_comment = score_data.get('comment', '')

                    # 获取max_score（优先从score_data获取，如果没有则从规则获取）
                    max_score = score_data.get('max_score')
                    if max_score is None or max_score == '':
                        try:
                            from app.models.grading import GradingRule
                            # 获取该课程的评分规则
                            rules = db.query(GradingRule).filter(
                                GradingRule.is_active == True,
                                GradingRule.course_name == submission.assignment.course_name
                            ).all()
                            grading_rules = {rule.section_type: rule for rule in rules}

                            # 查找对应的规则
                            rule = grading_rules.get(section_type)
                            if rule and rule.max_score:
                                max_score = rule.max_score
                            else:
                                max_score = 10.0  # 默认满分
                        except Exception as e:
                            max_score = 10.0  # 获取失败时使用默认值

                    # 确保教师输入的得分数据正确
                    try:
                        score = float(score) if score is not None else 0.0
                        max_score = float(max_score) if max_score is not None else 10.0

                        # 验证教师输入的得分合理性
                        if score > max_score:
                            logger.warning(f"教师输入得分 {score} 超过满分 {max_score}，调整为满分")
                            score = max_score
                        elif score < 0:
                            logger.warning(f"教师输入得分 {score} 为负数，调整为0分")
                            score = 0.0

                        # 计算扣分：扣分 = 满分 - 得分
                        deduction = max_score - score

                    except (ValueError, TypeError) as e:
                        logger.warning(f"教师评分数据格式错误: {e}，使用默认值")
                        score = 0.0
                        max_score = 10.0
                        deduction = 10.0

                    # 获取对应的AI分析数据（如果存在）
                    ai_section = ai_sections.get(section_type, {})
                    ai_reason = ai_section.get('reason', '') if ai_section else ''
                    ai_suggestion = ai_section.get('suggestion', '') if ai_section else ''

                    # 教师评语优先，AI评语作为补充
                    reason = teacher_comment or ai_reason
                    suggestion = ai_suggestion  # AI建议可以保留

                    detailed_scores[section_type] = {
                        'score': score,
                        'max_score': max_score,
                        'deduction': deduction,
                        'reason': reason,
                        'suggestion': suggestion,
                        'comment': teacher_comment,  # 保存原始教师评语
                        'ai_reason': ai_reason,      # 保存AI评语以备后用
                        'ai_suggestion': ai_suggestion
                    }
        except (json.JSONDecodeError, TypeError) as e:
            logger.warning(f"解析 manual_scores_json 失败: {e}")

    # 如果没有动态评分，尝试从 AI 分析中提取（仅作为备用方案）
    if not detailed_scores and ai_sections:
        # 获取该课程的评分规则，用于确定正确的满分
        grading_rules = {}
        try:
            from app.models.grading import GradingRule
            rules = db.query(GradingRule).filter(
                GradingRule.is_active == True
            ).all()
            grading_rules = {rule.section_type: rule for rule in rules}
        except Exception as e:
            logger.warning(f"获取评分规则失败: {e}")

        # 从 AI 分析中提取评分信息
        for section_type, ai_data in ai_sections.items():
            if isinstance(ai_data, dict):
                # 尝试从规则中获取满分
                max_score = 10.0
                if section_type in grading_rules:
                    max_score = grading_rules[section_type].max_score or 10.0
                
                # 从 AI 分析中提取分数（如果有）
                score = ai_data.get('score', 0)
                if score == 0:
                    # 如果没有分数，尝试从扣分计算
                    deduction = ai_data.get('score_deduction', 0)
                    score = max(0, max_score - deduction)

                detailed_scores[section_type] = {
                    'score': score,
                    'max_score': max_score,
                    'deduction': max_score - score,
                    'reason': ai_data.get('reason', ''),
                    'suggestion': ai_data.get('suggestion', '')
                }

    # 构建评分结果字典
    grading_data = {
        'total_score': grading_result.total_score,
        'detailed_scores': detailed_scores,
        'overall_comment': grading_result.overall_comment or '',
        'improvement_suggestions': grading_result.improvement_suggestions or ''
    }
    
    # 获取提交信息
    latest_version = submission.versions[-1] if submission.versions and len(submission.versions) > 0 else None
    submission_date = latest_version.submitted_at.strftime('%Y-%m-%d %H:%M:%S') if latest_version and latest_version.submitted_at else None
    
    # 生成PDF
    pdf_dir = Path(settings.UPLOAD_DIR) / "pdf_reports"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    
    pdf_filename = f"grading_report_{submission_id}.pdf"
    pdf_path = pdf_dir / pdf_filename
    
    generator = PDFReportGenerator()
    generator.generate_grading_report(
        output_path=str(pdf_path),
        student_name="学生",
        student_id="",
        assignment_title=submission.assignment.title,
        course_name=submission.assignment.course_name,
        grading_result=grading_data,
        submission_date=submission_date
    )
    
    return FileResponse(
        path=str(pdf_path),
        filename=pdf_filename,
        media_type='application/pdf'
    )


@router.get("/history")
async def get_grading_history(
    submission_id: Optional[int] = None,
    assignment_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    """获取批改历史"""
    from app.models.grading import GradingHistory
    
    query = db.query(GradingHistory)
    
    if submission_id:
        # 通过submission_id查找grading_result_id
        submission = db.query(Submission).options(
            selectinload(Submission.grading_result)
        ).filter(Submission.id == submission_id).first()
        if submission and submission.grading_result:
            query = query.filter(GradingHistory.grading_result_id == submission.grading_result.id)
        else:
            return []
    elif assignment_id:
        # 获取该作业的所有提交
        submissions = db.query(Submission).filter(Submission.assignment_id == assignment_id).all()
        grading_result_ids = [s.grading_result.id for s in submissions if s.grading_result]
        if grading_result_ids:
            query = query.filter(GradingHistory.grading_result_id.in_(grading_result_ids))
        else:
            return []
    else:
        # 如果没有指定条件，返回空列表
        return []
    
    history_records = query.order_by(GradingHistory.created_at.desc()).all()
    
    result = []
    for record in history_records:
        result.append({
            "id": record.id,
            "grading_result_id": record.grading_result_id,
            "action": record.action,
            "old_score": record.old_score,
            "new_score": record.new_score,
            "comment": record.comment,
            "created_at": record.created_at.isoformat() if record.created_at else None
        })
    
    return result


@router.get("/batch-results", response_model=List[BatchGradingResultResponse])
async def get_batch_grading_results(
    course_name: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """获取批量批改结果列表"""
    query = db.query(BatchGradingResult)
    
    if course_name:
        query = query.filter(BatchGradingResult.course_name == course_name)
    
    results = query.order_by(BatchGradingResult.created_at.desc()).all()
    return [BatchGradingResultResponse.model_validate(result) for result in results]


@router.get("/all-grading-results")
async def get_all_grading_results(
    course_name: Optional[str] = None,
    limit: int = 100,  # 添加分页限制，默认返回最近100条记录
    db: Session = Depends(get_db)
):
    """获取所有有批改结果的文档（包括TeacherDocument和BatchGradingResult）"""
    import json
    from datetime import datetime
    
    results = []
    
    # 1. 获取有批改结果的TeacherDocument
    teacher_docs_query = db.query(TeacherDocument).filter(
        TeacherDocument.metadata_json.isnot(None),
        TeacherDocument.metadata_json != ''
    )
    
    if course_name:
        teacher_docs_query = teacher_docs_query.filter(TeacherDocument.course_name == course_name)
    
    teacher_docs = teacher_docs_query.order_by(TeacherDocument.created_at.desc()).limit(limit).all()
    
    for doc in teacher_docs:
        try:
            metadata = json.loads(doc.metadata_json) if doc.metadata_json else {}
            grading_result = metadata.get('grading_result')
            
            if grading_result:
                # 提取批改时间
                last_grading_time = metadata.get('last_grading_time')
                created_at = datetime.fromisoformat(last_grading_time) if last_grading_time else doc.created_at
                
                results.append({
                    'id': doc.id,
                    'type': 'teacher_document',
                    'filename': doc.filename,
                    'student_name': doc.student_name or doc.author or '-',
                    'student_id': doc.student_id or '-',
                    'course_name': doc.course_name or '-',
                    'total_score': grading_result.get('total_score', 0),
                    'created_at': created_at.isoformat() if isinstance(created_at, datetime) else str(created_at),
                    'document_id': doc.id,
                    'batch_result_id': None,
                    'is_graded': True  # 有grading_result说明已批改
                })
        except Exception as e:
            logger.error(f"解析教师文档批改结果失败 - 文档ID: {doc.id}, 错误: {str(e)}")
            continue
    
    # 2. 获取BatchGradingResult
    batch_results_query = db.query(BatchGradingResult)

    if course_name:
        batch_results_query = batch_results_query.filter(BatchGradingResult.course_name == course_name)

    # 添加分页限制，按创建时间倒序排列
    batch_results = batch_results_query.order_by(BatchGradingResult.created_at.desc()).limit(limit).all()
    
    for batch_result in batch_results:
        # 判断是否已批改：有ai_analysis_json或total_score不为0
        is_graded = bool(batch_result.ai_analysis_json) or (batch_result.total_score is not None and batch_result.total_score != 0)
        
        results.append({
            'id': batch_result.id,
            'type': 'batch_result',
            'filename': batch_result.filename,
            'student_name': batch_result.student_name or '-',
            'student_id': batch_result.student_id or '-',
            'course_name': batch_result.course_name or '-',
            'total_score': batch_result.total_score or 0,
            'created_at': batch_result.created_at.isoformat() if batch_result.created_at else None,
            'document_id': None,
            'batch_result_id': batch_result.id,
            'is_graded': is_graded
        })
    
    # 按创建时间倒序排序
    results.sort(key=lambda x: x.get('created_at') or '', reverse=True)
    
    return results


@router.get("/batch-results/{result_id}", response_model=BatchGradingResultResponse)
async def get_batch_grading_result(
    result_id: int,
    db: Session = Depends(get_db)
):
    """获取单个批量批改结果详情"""
    result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == result_id
    ).first()
    
    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批改结果不存在"
        )
    
    return BatchGradingResultResponse.model_validate(result)


class BatchResultMetadataUpdate(BaseModel):
    """批量批改结果元数据更新"""
    student_name: Optional[str] = None
    student_id: Optional[str] = None
    course_name: Optional[str] = None
    # 额外的标题信息，存入 metadata_json 中，方便后续展示/导出
    assignment_title: Optional[str] = None
    document_title: Optional[str] = None


@router.put("/batch-results/{result_id}/metadata", response_model=BatchGradingResultResponse)
async def update_batch_result_metadata(
    result_id: int,
    metadata_update: BatchResultMetadataUpdate,
    db: Session = Depends(get_db)
):
    """更新批量批改结果的元数据（学生姓名、学号、课程名称）"""
    batch_result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == result_id
    ).first()

    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批改结果不存在"
        )

    # 先更新直接映射到表字段的基础信息
    base_update_dict = metadata_update.model_dump(
        exclude_unset=True,
        include={"student_name", "student_id", "course_name"},
    )
    for key, value in base_update_dict.items():
        if value is not None:
            setattr(batch_result, key, value)

    # 再把标题类字段落到 metadata_json，避免破坏现有结构
    title_update_dict = metadata_update.model_dump(
        exclude_unset=True,
        include={"assignment_title", "document_title"},
    )
    if title_update_dict:
        import json

        existing_metadata = {}
        if batch_result.metadata_json:
            try:
                existing_metadata = json.loads(batch_result.metadata_json)
            except json.JSONDecodeError:
                existing_metadata = {}

        existing_metadata.update(
            {k: v for k, v in title_update_dict.items() if v is not None}
        )
        batch_result.metadata_json = json.dumps(existing_metadata, ensure_ascii=False)

    db.commit()
    db.refresh(batch_result)
    return BatchGradingResultResponse.model_validate(batch_result)


@router.post("/batch-results/{result_id}/manual-grade", response_model=BatchGradingResultResponse)
async def manual_grade_batch_result(
    result_id: int,
    grading_data: ManualGradingRequest,
    db: Session = Depends(get_db)
):
    """手动批改批量上传的结果"""
    batch_result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == result_id
    ).first()
    
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批改结果不存在"
        )
    
    # 处理动态评分
    import json
    from app.models.grading import GradingRule
    
    manual_scores = {}
    total_score = 0.0
    
    for section_type, score_info in grading_data.scores.items():
        if isinstance(score_info, dict):
            score = score_info.get('score', 0.0)
            comment = score_info.get('comment', '')
            max_score = score_info.get('max_score', 10.0)
            rule_id = score_info.get('rule_id')
        else:
            score = float(score_info) if score_info is not None else 0.0
            comment = ''
            max_score = 10.0
            rule_id = None
        
        score = max(0.0, min(float(score), float(max_score)))
        
        manual_scores[section_type] = {
            'score': score,
            'max_score': max_score,
            'comment': comment,
            'rule_id': rule_id
        }
        total_score += score
    
    batch_result.manual_scores_json = json.dumps(manual_scores, ensure_ascii=False)
    batch_result.total_score = total_score
    batch_result.overall_comment = grading_data.overall_comment
    
    db.commit()
    db.refresh(batch_result)
    
    return BatchGradingResultResponse.model_validate(batch_result)


@router.get("/batch-task/{task_id}")
async def get_batch_task_status(
    task_id: int,
    db: Session = Depends(get_db)
):
    """Get batch grading task status"""
    import json

    task = db.query(BatchGradingTask).filter(BatchGradingTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch task not found"
        )

    # Parse JSON fields
    submission_ids = []
    failed_submission_ids = []
    try:
        if task.submission_ids_json:
            submission_ids = json.loads(task.submission_ids_json)
        if task.failed_submission_ids_json:
            failed_submission_ids = json.loads(task.failed_submission_ids_json)
    except json.JSONDecodeError:
        pass

    # Calculate progress percentage
    progress = 0.0
    if task.total_count > 0:
        progress = (task.completed_count + task.failed_count) / task.total_count * 100

    return {
        "id": task.id,
        "task_type": task.task_type,
        "status": task.status.value,
        "total_count": task.total_count,
        "completed_count": task.completed_count,
        "failed_count": task.failed_count,
        "progress": round(progress, 2),
        "submission_ids": submission_ids,
        "failed_submission_ids": failed_submission_ids,
        "error_message": task.error_message,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None
    }


@router.get("/current-batch-task")
async def get_current_batch_task(
    db: Session = Depends(get_db)
):
    """获取当前用户正在进行的批改任务（仅返回近期有更新的 RUNNING 任务，避免僵死任务一直显示进度）"""
    task = db.query(BatchGradingTask).filter(
        BatchGradingTask.status == BatchTaskStatus.RUNNING
    ).order_by(BatchGradingTask.created_at.desc()).first()

    if not task:
        return None

    threshold = datetime.now(timezone.utc) - timedelta(minutes=30)
    last_touch = task.updated_at or task.created_at
    if last_touch is not None:
        if last_touch.tzinfo is None:
            last_touch = last_touch.replace(tzinfo=timezone.utc)
        if last_touch < threshold:
            mark_stale_batch_tasks(db, older_than_minutes=30)
            return None

    # Parse JSON fields
    import json
    submission_ids = []
    failed_submission_ids = []
    try:
        if task.submission_ids_json:
            submission_ids = json.loads(task.submission_ids_json)
        if task.failed_submission_ids_json:
            failed_submission_ids = json.loads(task.failed_submission_ids_json)
    except json.JSONDecodeError:
        pass

    # Calculate progress percentage
    progress = 0.0
    if task.total_count > 0:
        progress = (task.completed_count + task.failed_count) / task.total_count * 100

    return {
        "id": task.id,
        "task_type": task.task_type,
        "status": task.status.value,
        "total_count": task.total_count,
        "completed_count": task.completed_count,
        "failed_count": task.failed_count,
        "progress": round(progress, 2),
        "submission_ids": submission_ids,
        "failed_submission_ids": failed_submission_ids,
        "error_message": task.error_message,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None
    }


@router.get("/batch-tasks/active")
async def get_active_batch_tasks(
    db: Session = Depends(get_db)
):
    """获取当前用户所有正在进行的批改任务"""
    import json

    # 获取所有正在运行的批改任务（状态为pending或running）
    active_tasks = db.query(BatchGradingTask).filter(
        BatchGradingTask.status.in_([BatchTaskStatus.PENDING, BatchTaskStatus.RUNNING])
    ).all()

    result = []
    for task in active_tasks:
        # Parse JSON fields
        submission_ids = []
        failed_submission_ids = []
        try:
            if task.submission_ids_json:
                submission_ids = json.loads(task.submission_ids_json)
            if task.failed_submission_ids_json:
                failed_submission_ids = json.loads(task.failed_submission_ids_json)
        except json.JSONDecodeError:
            pass

        # Calculate progress percentage
        progress = 0.0
        if task.total_count > 0:
            progress = (task.completed_count + task.failed_count) / task.total_count * 100

        result.append({
            "id": task.id,
            "task_type": task.task_type,
            "status": task.status.value,
            "total_count": task.total_count,
            "completed_count": task.completed_count,
            "failed_count": task.failed_count,
            "progress": round(progress, 2),
            "submission_ids": submission_ids,
            "failed_submission_ids": failed_submission_ids,
            "error_message": task.error_message,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        })

    return {"active_tasks": result}


@router.delete("/batch-results/{result_id}")
async def delete_batch_grading_result(
    result_id: int,
    db: Session = Depends(get_db)
):
    """删除批量批改结果"""
    from pathlib import Path
    from app.utils.logger import get_logger
    
    logger = get_logger("grading")
    
    batch_result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == result_id
    ).first()
    
    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批改结果不存在"
        )
    
    file_path = batch_result.file_path
    filename = batch_result.filename
    
    # 删除文件（如果存在）
    if file_path:
        try:
            file_path_obj = Path(file_path)
            if file_path_obj.exists():
                file_path_obj.unlink()
                logger.info(f"删除批量批改结果文件: {file_path}")
        except Exception as e:
            logger.warning(f"删除文件失败: {file_path}, 错误: {str(e)}", exc_info=True)
            # 即使文件删除失败，也继续删除数据库记录
    
    # 删除数据库记录
    db.delete(batch_result)
    db.commit()
    
    logger.info(f"删除批量批改结果: {filename} (ID: {result_id})")
    
    return {"message": "批量批改结果已成功删除"}


@router.post("/batch-results/batch-grade")
async def batch_grade_batch_results(
    result_ids: List[int],
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """批量批改多个批量批改结果"""
    if not result_ids or len(result_ids) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少选择一个批改结果"
        )

    # 查询所有需要批改的结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.id.in_(result_ids)
    ).all()

    if len(batch_results) != len(result_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="部分批改结果不存在"
        )

    # 创建批量批改任务记录（用于进度跟踪）
    import json
    from datetime import datetime
    batch_task = BatchGradingTask(
        user_id=1,
        task_type="batch_results_batch_grade",  # 区分不同类型的批量任务
        total_count=len(result_ids),
        completed_count=0,
        failed_count=0,
        status=BatchTaskStatus.PENDING,
        submission_ids_json=json.dumps(result_ids, ensure_ascii=False),  # 这里存储的是batch_result_ids
        failed_submission_ids_json=json.dumps([], ensure_ascii=False)
    )
    db.add(batch_task)
    db.commit()
    db.refresh(batch_task)

    # 在后台任务中执行批量批改
    async def run_batch_grading():
        from app.database import SessionLocal
        background_db = SessionLocal()
        failed_ids = []

        try:
            # 更新任务状态为运行中
            task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
            if not task:
                return

            task.status = BatchTaskStatus.RUNNING
            background_db.commit()

            grader = AutoGrader(background_db, user_id=1)

            # 处理每个批改结果
            for result_id in result_ids:
                try:
                    batch_result = background_db.query(BatchGradingResult).filter(
                        BatchGradingResult.id == result_id
                    ).first()

                    if not batch_result:
                        logger.warning(f"批量批改结果不存在: {result_id}")
                        task.failed_count += 1
                        failed_ids.append(result_id)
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
                    batch_result.ai_analysis_json = json.dumps(grading_result.get('ai_analysis', {}), ensure_ascii=False)
                    batch_result.improvement_suggestions = grading_result.get('improvement_suggestions')
                    batch_result.confidence_score = grading_result.get('confidence_score')

                    task.completed_count += 1
                    background_db.commit()
                    logger.info(f"批量批改完成: {batch_result.filename} (ID: {result_id}), 总分: {batch_result.total_score}")

                except Exception as e:
                    logger.error(f"批量批改失败: {result_id}", exc_info=True)
                    background_db.rollback()
                    task.failed_count += 1
                    failed_ids.append(result_id)

                # 更新失败ID列表
                task.failed_submission_ids_json = json.dumps(failed_ids, ensure_ascii=False)
                background_db.commit()

            # 更新任务状态为完成
            task.status = BatchTaskStatus.COMPLETED
            task.completed_at = datetime.utcnow()
            task.failed_submission_ids_json = json.dumps(failed_ids, ensure_ascii=False)
            background_db.commit()

        except Exception as e:
            import traceback
            error_message = str(e)
            error_trace = traceback.format_exc()
            logger.error(f"批量批改任务失败 - 任务ID: {batch_task.id}", exc_info=True)

            task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
            if task:
                task.status = BatchTaskStatus.FAILED
                task.error_message = error_message
                task.completed_at = datetime.utcnow()
                background_db.commit()
        finally:
            background_db.close()

    background_tasks.add_task(run_batch_grading)

    return {
        "message": f"已开始批量批改 {len(result_ids)} 个文档",
        "count": len(result_ids),
        "task_id": batch_task.id  # 返回任务ID，用于前端查询进度
    }


@router.post("/batch-results/{result_id}/auto-grade")
async def auto_grade_batch_result(
    result_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """自动批改单个批量批改结果"""
    batch_result = db.query(BatchGradingResult).filter(
        BatchGradingResult.id == result_id
    ).first()

    if not batch_result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批量批改结果不存在"
        )

    # 在后台任务中执行批改
    result_id_capture = result_id

    async def run_single_grading():
        from app.database import SessionLocal
        import json
        background_db = SessionLocal()
        try:
            grader = AutoGrader(background_db, user_id=1)
            br = background_db.query(BatchGradingResult).filter(
                BatchGradingResult.id == result_id_capture
            ).first()
            if not br:
                logger.error(f"批量批改结果不存在: {result_id_capture}")
                return

            grading_result = await grader.grade_submission(
                submission_id=0,
                file_path=br.file_path,
                filename=br.filename,
                student_name=br.student_name or "未知学生",
                course_name=br.course_name or "未知课程"
            )

            br.total_score = grading_result.get('total_score', 0.0)
            br.ai_analysis_json = json.dumps(grading_result.get('ai_analysis', {}), ensure_ascii=False)
            br.improvement_suggestions = grading_result.get('improvement_suggestions')
            br.confidence_score = grading_result.get('confidence_score')
            br.updated_at = func.now()

            background_db.commit()
            logger.info(f"批量批改结果自动批改完成: {br.filename}")

        except Exception as e:
            logger.error(f"批量批改结果自动批改失败: {result_id_capture}", exc_info=True)
            background_db.rollback()
        finally:
            background_db.close()

    background_tasks.add_task(run_single_grading)

    return {
        "message": "已开始自动批改",
        "result_id": result_id
    }


@router.post("/batch-delete")
async def batch_delete_grading_results(
    records: List[dict],
    db: Session = Depends(get_db)
):
    """
    批量删除批改结果记录

    records格式: [{"id": int, "type": "teacher_document"|"batch_result"}]
    """
    if not records or len(records) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少选择一个记录进行删除"
        )

    deleted_count = 0
    errors = []

    for record in records:
        record_id = record.get('id')
        record_type = record.get('type')

        if not record_id or not record_type:
            errors.append(f"记录格式错误: {record}")
            continue

        try:
            if record_type == 'teacher_document':
                # 删除教师文档
                doc = db.query(TeacherDocument).filter(TeacherDocument.id == record_id).first()
                if not doc:
                    errors.append(f"教师文档不存在: {record_id}")
                    continue

                # 检查权限
                if doc.uploaded_by != 1:
                    errors.append(f"无权限删除教师文档: {record_id}")
                    continue

                # 删除文件
                from pathlib import Path
                file_path = Path(doc.file_path)
                if file_path.exists():
                    try:
                        file_path.unlink()
                        logger.info(f"删除教师文档文件: {file_path}")
                    except Exception as e:
                        logger.warning(f"删除文件失败: {file_path}, 错误: {str(e)}")

                # 删除数据库记录
                db.delete(doc)
                logger.info(f"删除教师文档: {doc.filename} (ID: {record_id})")

            elif record_type == 'batch_result':
                # 删除批量批改结果
                batch_result = db.query(BatchGradingResult).filter(BatchGradingResult.id == record_id).first()
                if not batch_result:
                    errors.append(f"批量批改结果不存在: {record_id}")
                    continue

                # 删除文件
                from pathlib import Path
                file_path = Path(batch_result.file_path) if batch_result.file_path else None
                if file_path and file_path.exists():
                    try:
                        file_path.unlink()
                        logger.info(f"删除批量批改结果文件: {file_path}")
                    except Exception as e:
                        logger.warning(f"删除文件失败: {file_path}, 错误: {str(e)}")

                # 删除数据库记录
                db.delete(batch_result)
                logger.info(f"删除批量批改结果: {batch_result.filename} (ID: {record_id})")

            else:
                errors.append(f"未知的记录类型: {record_type}")
                continue

            deleted_count += 1

        except Exception as e:
            logger.error(f"删除记录失败 - ID: {record_id}, 类型: {record_type}, 错误: {str(e)}", exc_info=True)
            errors.append(f"删除失败 - ID: {record_id}, 错误: {str(e)}")

    # 提交所有更改
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"数据库提交失败: {str(e)}"
        )

    # 返回结果
    result_message = f"成功删除 {deleted_count} 个记录"
    if errors:
        result_message += f"，{len(errors)} 个记录删除失败"

    return {
        "message": result_message,
        "deleted_count": deleted_count,
        "error_count": len(errors),
        "errors": errors if errors else None
    }


@router.get("/batch-tasks/{task_id}/batch-results")
async def get_batch_task_results(
    task_id: int,
    db: Session = Depends(get_db)
):
    """获取批量任务的批改结果列表"""
    import json
    from app.models.batch_task import BatchGradingTask
    from app.models.grading import BatchGradingResult

    task = db.query(BatchGradingTask).filter(BatchGradingTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="批量任务不存在"
        )

    # 获取任务关联的批改结果ID
    batch_result_ids = json.loads(task.submission_ids_json) if task.submission_ids_json else []

    if not batch_result_ids:
        return {"results": []}

    # 查询批改结果
    batch_results = db.query(BatchGradingResult).filter(
        BatchGradingResult.id.in_(batch_result_ids)
    ).all()

    results = []
    for result in batch_results:
        results.append({
            "id": result.id,
            "filename": result.filename,
            "student_name": result.student_name,
            "student_id": result.student_id,
            "course_name": result.course_name,
            "total_score": result.total_score,
            "created_at": result.created_at.isoformat() if result.created_at else None,
            "is_graded": result.total_score > 0 or result.ai_analysis_json is not None
        })

    return {"results": results}
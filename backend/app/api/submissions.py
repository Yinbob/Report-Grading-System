"""
教师批量上传（生成 BatchGradingResult）。不再提供学生作业提交接口。
"""
import asyncio
import json
import os
import re
import tempfile
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.file_processor.processor import FileProcessor
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.models.grading import BatchGradingResult, GradingRule
from app.services.teacher_document_upload import persist_teacher_document_row
from app.utils.common import normalize_upload_basename
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/submissions", tags=["submissions"])
logger = get_logger("submissions")

_batch_upload_semaphore = asyncio.Semaphore(3)


class BatchUploadResponse(BaseModel):
    success_count: int
    error_count: int
    results: List[Dict[str, Any]]
    batch_task_id: Optional[int] = None

    class Config:
        arbitrary_types_allowed = True


@router.post("/batch-upload", response_model=BatchUploadResponse)
async def batch_upload_submissions(
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = File(...),
    course_name: Optional[str] = Form(None),
    auto_grade: bool = Form(False),
    vote_enabled: bool = Form(False),
    vote_count: int = Form(3),
    model_weights: str = Form(""),
    db: Session = Depends(get_db),
):
    if not files or len(files) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="请至少上传一个文件",
        )

    file_processor = FileProcessor()
    metadata_extractor = MetadataExtractor()

    if course_name:
        grading_rules = (
            db.query(GradingRule)
            .filter(GradingRule.is_active == True, GradingRule.course_name == course_name)
            .all()
        )
    else:
        grading_rules = db.query(GradingRule).filter(GradingRule.is_active == True).all()
    expected_sections = [rule.section_type for rule in grading_rules] if grading_rules else None

    results = []
    success_count = 0
    error_count = 0
    uploaded_batch_result_ids: List[int] = []

    async with _batch_upload_semaphore:
        for file in files:
            upload_basename = normalize_upload_basename(file.filename or "")
            result: Dict[str, Any] = {
                "filename": upload_basename,
                "success": False,
                "message": "",
                "grading_result": None,
            }
            temp_file_path = None
            try:
                file_content = await file.read()
                file_size = len(file_content)

                if file_size > 10 * 1024 * 1024:
                    result["message"] = "文件大小超过10MB"
                    error_count += 1
                    continue

                filename_metadata = metadata_extractor.extract_from_filename(upload_basename)
                student_name = filename_metadata.get("student_name", "未知学生")
                extracted_course_name = filename_metadata.get("course_name") or course_name or "未知课程"

                safe_filename = re.sub(r'[<>:"/\\|?*]', "_", upload_basename)

                temp_dir = tempfile.gettempdir()
                temp_file_path = os.path.join(temp_dir, f"batch_upload_{1}_{safe_filename}")
                with open(temp_file_path, "wb") as f:
                    f.write(file_content)

                is_valid, err_msg = file_processor.validate_file(upload_basename, file_size)
                if not is_valid:
                    result["message"] = err_msg or "文件格式或大小无效"
                    error_count += 1
                    continue

                teacher_doc = await persist_teacher_document_row(
                    db,
                    file_content,
                    upload_basename,
                    extracted_course_name,
                    uploaded_by=1,
                    file_processor=file_processor,
                    metadata_extractor=metadata_extractor,
                )

                metadata = await metadata_extractor.extract_all_metadata(
                    teacher_doc.file_path,
                    upload_basename,
                    expected_sections=expected_sections,
                    process_images=False,
                )

                batch_result = BatchGradingResult(
                    teacher_document_id=teacher_doc.id,
                    filename=teacher_doc.filename,
                    file_path=teacher_doc.file_path,
                    file_size=teacher_doc.file_size,
                    student_name=teacher_doc.student_name or student_name,
                    student_id=teacher_doc.student_id or filename_metadata.get("student_id"),
                    course_name=teacher_doc.course_name or extracted_course_name,
                    grader_id=1,
                    total_score=0.0,
                    overall_comment=None,
                    ai_analysis_json=None,
                    improvement_suggestions=None,
                    metadata_json=json.dumps(metadata, ensure_ascii=False),
                )
                db.add(batch_result)
                db.commit()
                db.refresh(batch_result)

                result["success"] = True
                result["message"] = "上传完成"
                result["batch_result_id"] = batch_result.id
                result["teacher_document_id"] = teacher_doc.id
                success_count += 1
                uploaded_batch_result_ids.append(batch_result.id)

            except Exception as e:
                logger.error(f"处理文件失败: {file.filename}", exc_info=True)
                result["message"] = f"上传失败: {str(e)}"
                error_count += 1
            finally:
                if temp_file_path and os.path.exists(temp_file_path):
                    try:
                        os.remove(temp_file_path)
                    except Exception:
                        logger.warning(f"删除临时文件失败: {temp_file_path}", exc_info=True)
                results.append(result)

    batch_task_id = None
    if auto_grade and uploaded_batch_result_ids:
        from app.models.batch_task import BatchGradingTask, BatchTaskStatus

        try:
            _weights = json.loads(model_weights) if model_weights else {}
        except (ValueError, TypeError):
            _weights = {}

        batch_task = BatchGradingTask(
            user_id=1,
            task_type="batch_upload_auto_grade",
            total_count=len(uploaded_batch_result_ids),
            completed_count=0,
            failed_count=0,
            status=BatchTaskStatus.PENDING,
            submission_ids_json=json.dumps(uploaded_batch_result_ids, ensure_ascii=False),
            failed_submission_ids_json=json.dumps([], ensure_ascii=False),
            vote_config_json=json.dumps({
                "enabled": vote_enabled,
                "count": vote_count,
                "weights": _weights,
            }, ensure_ascii=False) if vote_enabled else None,
        )
        db.add(batch_task)
        db.commit()
        db.refresh(batch_task)
        batch_task_id = batch_task.id

        async def run_batch_grading_task():
            from app.database import SessionLocal
            from app.core.auto_grading.grader import AutoGrader

            background_db = SessionLocal()
            try:
                task = background_db.query(BatchGradingTask).filter(BatchGradingTask.id == batch_task.id).first()
                if not task:
                    return
                task.status = BatchTaskStatus.RUNNING
                background_db.commit()

                grader = AutoGrader(background_db, user_id=1)
                grader.set_vote_config(enabled=vote_enabled, count=vote_count, weights=_weights)
                active_rules = background_db.query(GradingRule).filter(GradingRule.is_active == True).all()
                full_total_score = sum(float(r.max_score or 0.0) for r in active_rules)
                full_sections = {
                    r.section_type: {
                        "score_deduction": 0,
                        "reason": "",
                        "suggestion": "",
                        "grading_failed": False,
                    }
                    for r in active_rules
                }

                for batch_result_id in uploaded_batch_result_ids:
                    try:
                        batch_result = (
                            background_db.query(BatchGradingResult)
                            .filter(BatchGradingResult.id == batch_result_id)
                            .first()
                        )
                        if not batch_result:
                            task.failed_count += 1
                            continue

                        grading_result = await grader.grade_submission(
                            submission_id=0,
                            file_path=batch_result.file_path,
                            filename=batch_result.filename,
                            student_name=batch_result.student_name or "未知学生",
                            course_name=batch_result.course_name or "未知课程",
                        )

                        batch_result.total_score = grading_result.get("total_score", 0.0)
                        batch_result.ai_analysis_json = json.dumps(
                            grading_result.get("ai_analysis", {}),
                            ensure_ascii=False,
                        )
                        batch_result.improvement_suggestions = grading_result.get("improvement_suggestions")

                        task.completed_count += 1
                        background_db.commit()

                        logger.info(
                            "批量批改完成: %s (ID: %s), 总分: %s, grading_wall_seconds: %s",
                            batch_result.filename,
                            batch_result_id,
                            batch_result.total_score,
                            grading_result.get("grading_wall_seconds"),
                        )

                    except Exception as e:
                        logger.error(f"批量批改失败: {batch_result_id}", exc_info=True)
                        task.failed_count += 1
                        if "batch_result" in locals() and batch_result:
                            batch_result.total_score = full_total_score
                            batch_result.ai_analysis_json = json.dumps(
                                {"sections": full_sections},
                                ensure_ascii=False,
                            )
                            batch_result.improvement_suggestions = f"自动批改失败: {str(e)}（已按满分兜底）"
                            background_db.commit()
                        else:
                            background_db.rollback()

                task.status = BatchTaskStatus.COMPLETED
                task.completed_at = datetime.utcnow()
                background_db.commit()

            except Exception as e:
                logger.error(f"批量批改任务失败 - 任务ID: {batch_task.id}", exc_info=True)
                if "task" in locals():
                    task.status = BatchTaskStatus.FAILED
                    background_db.commit()
            finally:
                background_db.close()

        background_tasks.add_task(run_batch_grading_task)

    return BatchUploadResponse(
        success_count=success_count,
        error_count=error_count,
        results=results,
        batch_task_id=batch_task_id,
    )

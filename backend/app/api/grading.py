"""
Grading API routes
"""
import asyncio
import json
from datetime import datetime, timezone, timedelta
from typing import List, Optional
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks, Response
from sqlalchemy.orm import Session, defer
from sqlalchemy import and_, func, or_
from app.database import get_db, utc_now
from app.models.grading import GradingRule, BatchGradingResult
from app.models.batch_task import BatchGradingTask, BatchTaskStatus
from app.models.teacher_document import TeacherDocument
from app.schemas.grading import ManualGradingRequest, BatchGradingResultResponse
from app.core.auto_grading.grader import AutoGrader
from app.utils.common import normalize_upload_basename
from app.utils.grading_payload import grading_result_dict_from_batch_row
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/grading", tags=["grading"])
logger = get_logger("grading")


class BatchGradeRequest(BaseModel):
    """批量批改请求（含投票配置）"""
    result_ids: List[int]
    vote_enabled: bool = False
    vote_count: int = 3
    model_weights: str = ""  # JSON: '{"1": 1.0, "2": 1.2}'



def _strip_grading_result_from_teacher_metadata(doc: TeacherDocument) -> None:
    """新批改结果写入 batch_grading_results 后，避免 metadata 中旧 grading_result 与真源冲突。"""
    if not doc.metadata_json:
        return
    try:
        meta = json.loads(doc.metadata_json)
    except json.JSONDecodeError:
        return
    if "grading_result" not in meta:
        return
    meta.pop("grading_result", None)
    doc.metadata_json = json.dumps(meta, ensure_ascii=False)


def _upsert_teacher_document_batch_result(
    db: Session,
    doc: TeacherDocument,
    ai_result: dict,
    grader_id: int,
) -> None:
    """教师文档批改结果写入 batch_grading_results（按文档 id 覆盖最新一条）。"""
    br = (
        db.query(BatchGradingResult)
        .filter(BatchGradingResult.teacher_document_id == doc.id)
        .order_by(BatchGradingResult.id.desc())
        .first()
    )
    if br is None:
        br = BatchGradingResult(
            teacher_document_id=doc.id,
            filename=doc.filename,
            file_path=doc.file_path,
            file_size=doc.file_size,
            student_name=doc.student_name,
            student_id=doc.student_id,
            course_name=doc.course_name,
            grader_id=grader_id,
            total_score=0.0,
            metadata_json=doc.metadata_json,
        )
        db.add(br)
        db.flush()

    br.filename = doc.filename
    br.file_path = doc.file_path
    br.file_size = doc.file_size
    br.student_name = doc.student_name
    br.student_id = doc.student_id
    br.course_name = doc.course_name
    br.total_score = float(ai_result.get("total_score") or 0.0)
    br.ai_analysis_json = json.dumps(ai_result.get("ai_analysis", {}), ensure_ascii=False)
    br.improvement_suggestions = ai_result.get("improvement_suggestions")

    _strip_grading_result_from_teacher_metadata(doc)
    # 显式刷新时间戳，便于前端轮询区分「重新批改」前后（避免仅依赖 ORM onupdate 在部分库上不变）
    br.updated_at = utc_now()


def mark_stale_batch_tasks(db: Session, older_than_minutes: int = 30) -> int:
    """将超过指定分钟数未更新的 RUNNING / PENDING 批改任务标记为 FAILED，返回处理数量。"""
    threshold = datetime.now(timezone.utc) - timedelta(minutes=older_than_minutes)
    tasks = db.query(BatchGradingTask).filter(
        BatchGradingTask.status.in_([BatchTaskStatus.RUNNING, BatchTaskStatus.PENDING])
    ).all()
    count = 0
    for task in tasks:
        last = task.updated_at or task.created_at
        if last is None:
            continue
        if getattr(last, "tzinfo", None) is None:
            last = last.replace(tzinfo=timezone.utc)
        if last < threshold:
            prev = task.status
            task.status = BatchTaskStatus.FAILED
            task.completed_at = datetime.now(timezone.utc)
            if prev == BatchTaskStatus.PENDING:
                suffix = "; 长时间未开始（可能进程重启或后台任务未执行），已自动标记为失败"
            else:
                suffix = "; 超时未更新，已自动标记为失败"
            task.error_message = (task.error_message or "").strip() + suffix
            count += 1
    if count:
        db.commit()
    return count


@router.get("/todo", response_model=List[dict])
async def get_todo_list():
    """已不再使用学生提交，待办列表始终为空。"""
    return []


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

                grader_uid = int(background_doc.uploaded_by or 1)
                _upsert_teacher_document_batch_result(
                    background_db,
                    background_doc,
                    ai_result,
                    grader_id=grader_uid,
                )
                background_db.commit()
                
                logger.info(
                    "教师文档批改完成 - 文档ID: %s, 总分: %s, grading_wall_seconds: %s",
                    document_id,
                    ai_result.get("total_score", 0),
                    ai_result.get("grading_wall_seconds"),
                )
            except Exception as e:
                error_message = str(e)
                logger.error(
                    f"教师文档自动批改失败 - 文档ID: {document_id}",
                    extra={"error": error_message},
                    exc_info=True
                )
                
                from app.models.grading import GradingRule
                active_rules = background_db.query(GradingRule).filter(GradingRule.is_active == True).all()
                full_total_score = sum(float(r.max_score or 0.0) for r in active_rules)
                
                detailed_scores = {
                    r.section_type: {
                        "score": float(r.max_score or 0.0),
                        "max_score": float(r.max_score or 0.0),
                        "weight": 1.0,
                        "deduction": 0.0,
                        "reason": "",
                        "suggestion": "",
                        "examples": [],
                        "details": [],
                    }
                    for r in active_rules
                }
                
                sections = {
                    r.section_type: {
                        "score_deduction": 0,
                        "reason": "",
                        "suggestion": "",
                        "grading_failed": False,
                        "max_score": float(r.max_score or 0.0),
                    }
                    for r in active_rules
                }
                
                ai_result = {
                    "total_score": round(full_total_score, 2),
                    "detailed_scores": detailed_scores,
                    "ai_analysis": {"sections": sections, "detailed_scores": detailed_scores},
                    "improvement_suggestions": f"自动批改失败: {error_message}（已按满分兜底）",
                }

                grader_uid = int(background_doc.uploaded_by or 1)
                _upsert_teacher_document_batch_result(
                    background_db,
                    background_doc,
                    ai_result,
                    grader_id=grader_uid,
                )
                background_db.commit()
        finally:
            background_db.close()
    
    background_tasks.add_task(run_auto_grading)
    
    return {"message": "自动批改已开始", "document_id": document_id}


@router.get("/teacher-documents/{document_id}/result")
async def get_teacher_document_grading_result(
    document_id: int,
    response: Response,
    db: Session = Depends(get_db),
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
    
    br = (
        db.query(BatchGradingResult)
        .filter(BatchGradingResult.teacher_document_id == doc.id)
        .order_by(BatchGradingResult.id.desc())
        .first()
    )
    grading_result = grading_result_dict_from_batch_row(br)
    if grading_result is None and doc.metadata_json:
        try:
            metadata = json.loads(doc.metadata_json)
            grading_result = metadata.get("grading_result")
        except json.JSONDecodeError as e:
            logger.debug("metadata_json 解析失败 doc_id=%s: %s", doc.id, e)

    # 供前端轮询判断「是否已产生新一轮批改写入」（重新批改时 grading_result 一直非空，不能仅靠其真假判断）
    result_updated_at: Optional[str] = None
    if br is not None:
        ts = br.updated_at or br.created_at
        if ts is not None:
            result_updated_at = ts.isoformat()

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"

    return {
        "document_id": doc.id,
        "grading_result": grading_result,
        "result_updated_at": result_updated_at,
        "document": {
            "id": doc.id,
            "filename": doc.filename,
            "title": doc.title,
            "author": doc.author,
            "student_name": doc.student_name,
            "course_name": doc.course_name
        }
    }


@router.get("/history")
async def get_grading_history():
    """已不再按学生提交查询批改历史；保留接口以兼容旧客户端，返回空列表。"""
    return []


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


def _sync_fetch_all_grading_results(course_name: Optional[str], limit: int) -> list:
    """在线程中执行，避免阻塞事件循环；不加载 structured_content_json / 大段 ai_analysis。"""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        results: list = []

        teacher_docs_query = (
            db.query(TeacherDocument)
            .options(defer(TeacherDocument.structured_content_json))
            .filter(
                TeacherDocument.metadata_json.isnot(None),
                TeacherDocument.metadata_json != "",
            )
        )
        if course_name:
            teacher_docs_query = teacher_docs_query.filter(TeacherDocument.course_name == course_name)
        teacher_docs = teacher_docs_query.order_by(TeacherDocument.created_at.desc()).limit(limit).all()

        linked_teacher_doc_ids = {
            tid
            for (tid,) in db.query(BatchGradingResult.teacher_document_id)
            .filter(BatchGradingResult.teacher_document_id.isnot(None))
            .distinct()
            .all()
            if tid is not None
        }

        for doc in teacher_docs:
            try:
                metadata = json.loads(doc.metadata_json) if doc.metadata_json else {}
                grading_result = metadata.get("grading_result")
                if doc.id in linked_teacher_doc_ids:
                    continue
                if grading_result:
                    last_grading_time = metadata.get("last_grading_time")
                    created_at = (
                        datetime.fromisoformat(last_grading_time)
                        if last_grading_time
                        else doc.created_at
                    )
                    results.append(
                        {
                            "id": doc.id,
                            "type": "teacher_document",
                            "filename": doc.filename,
                            "student_name": doc.student_name or doc.author or "-",
                            "student_id": doc.student_id or "-",
                            "course_name": doc.course_name or "-",
                            "total_score": grading_result.get("total_score", 0),
                            "created_at": created_at.isoformat()
                            if isinstance(created_at, datetime)
                            else str(created_at),
                            "document_id": doc.id,
                            "batch_result_id": None,
                            "is_graded": True,
                        }
                    )
            except Exception as e:
                logger.error("解析教师文档批改结果失败 - 文档ID: %s, 错误: %s", doc.id, e)
                continue

        batch_results_query = db.query(
            BatchGradingResult.id,
            BatchGradingResult.filename,
            BatchGradingResult.student_name,
            BatchGradingResult.student_id,
            BatchGradingResult.course_name,
            BatchGradingResult.total_score,
            BatchGradingResult.created_at,
            BatchGradingResult.updated_at,
            BatchGradingResult.teacher_document_id,
            or_(
                func.length(func.coalesce(BatchGradingResult.ai_analysis_json, "")) > 0,
                and_(
                    BatchGradingResult.total_score.isnot(None),
                    BatchGradingResult.total_score != 0.0,
                ),
            ).label("is_graded"),
        )
        if course_name:
            batch_results_query = batch_results_query.filter(BatchGradingResult.course_name == course_name)
        batch_rows = (
            batch_results_query.order_by(BatchGradingResult.created_at.desc()).limit(limit).all()
        )

        for row in batch_rows:
            bid, fn, sn, sid, cn, ts, ca, ua, teacher_doc_id, is_graded = row
            list_at = (ua or ca) if is_graded else ca
            results.append(
                {
                    "id": bid,
                    "type": "batch_result",
                    "filename": normalize_upload_basename(fn),
                    "student_name": sn or "-",
                    "student_id": sid or "-",
                    "course_name": cn or "-",
                    "total_score": ts or 0,
                    "created_at": list_at.isoformat() if list_at else None,
                    "document_id": teacher_doc_id,
                    "batch_result_id": bid,
                    "is_graded": bool(is_graded),
                }
            )

        results.sort(key=lambda x: x.get("created_at") or "", reverse=True)
        return results
    finally:
        db.close()


@router.get("/all-grading-results")
async def get_all_grading_results(
    course_name: Optional[str] = None,
    limit: int = 100,
):
    """获取所有有批改结果的文档（包括TeacherDocument和BatchGradingResult）。"""
    return await asyncio.to_thread(_sync_fetch_all_grading_results, course_name, limit)


@router.get("/batch-results/{result_id}", response_model=BatchGradingResultResponse)
async def get_batch_grading_result(
    result_id: int,
    response: Response,
    db: Session = Depends(get_db),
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

    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"

    return BatchGradingResultResponse.model_validate(result)


class BatchResultMetadataUpdate(BaseModel):
    """批量批改结果元数据更新"""
    student_name: Optional[str] = None
    student_id: Optional[str] = None
    course_name: Optional[str] = None
    filename: Optional[str] = None
    # 额外的标题信息，存入 metadata_json 中，方便后续展示/导出
    assignment_title: Optional[str] = None
    document_title: Optional[str] = None


@router.put("/batch-results/{result_id}/metadata", response_model=BatchGradingResultResponse)
async def update_batch_result_metadata(
    result_id: int,
    metadata_update: BatchResultMetadataUpdate,
    db: Session = Depends(get_db)
):
    """更新批量批改结果的元数据（学生姓名、学号、课程名称、文件名）"""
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
        include={"student_name", "student_id", "course_name", "filename"},
    )
    fn_raw = base_update_dict.pop("filename", None)
    for key, value in base_update_dict.items():
        if value is not None:
            setattr(batch_result, key, value)
    if fn_raw is not None:
        fn = normalize_upload_basename(str(fn_raw)).strip()
        if fn:
            batch_result.filename = fn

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
    
    import json
    from app.core.grading_score import build_batch_manual_scores

    manual_scores, total_score = build_batch_manual_scores(db, grading_data.scores)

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

    # 轮询此接口时同步清理僵死任务，避免前端一直查到 running
    mark_stale_batch_tasks(db, older_than_minutes=30)
    db.refresh(task)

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


@router.post("/batch-task/{task_id}/abandon")
async def abandon_batch_task(
    task_id: int,
    db: Session = Depends(get_db)
):
    """将仍处于 pending/running 的批量任务手动标记为失败，用于清理界面上的僵死任务。"""
    task = db.query(BatchGradingTask).filter(BatchGradingTask.id == task_id).first()
    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Batch task not found"
        )
    if task.status not in (BatchTaskStatus.PENDING, BatchTaskStatus.RUNNING):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅可放弃进行中的任务（pending 或 running）"
        )
    task.status = BatchTaskStatus.FAILED
    task.completed_at = datetime.now(timezone.utc)
    base = (task.error_message or "").strip()
    task.error_message = (base + "; " if base else "") + "用户手动放弃任务"
    db.commit()
    db.refresh(task)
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
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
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

    # 已关联教师文档时，文件由 teacher_documents 行持有，仅删结果行
    if batch_result.teacher_document_id is None and file_path:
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
    payload: "BatchGradeRequest",
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """批量批改多个批量批改结果"""
    result_ids = payload.result_ids
    vote_enabled = payload.vote_enabled
    vote_count = payload.vote_count
    try:
        _weights = json.loads(payload.model_weights) if payload.model_weights else {}
    except (ValueError, TypeError):
        _weights = {}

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
    from datetime import datetime
    batch_task = BatchGradingTask(
        user_id=1,
        task_type="batch_results_batch_grade",  # 区分不同类型的批量任务
        total_count=len(result_ids),
        completed_count=0,
        failed_count=0,
        status=BatchTaskStatus.PENDING,
        submission_ids_json=json.dumps(result_ids, ensure_ascii=False),  # 这里存储的是batch_result_ids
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
            grader.set_vote_config(enabled=vote_enabled, count=vote_count, weights=_weights)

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

                    task.completed_count += 1
                    background_db.commit()
                    logger.info(
                        "批量批改完成: %s (ID: %s), 总分: %s, grading_wall_seconds: %s",
                        batch_result.filename,
                        result_id,
                        batch_result.total_score,
                        grading_result.get("grading_wall_seconds"),
                    )

                except Exception as e:
                    logger.error(f"批量批改失败: {result_id}", exc_info=True)
                    background_db.rollback()
                    
                    # 保存错误信息到批改结果中
                    batch_result.total_score = 0.0
                    batch_result.overall_comment = f"批改失败: {str(e)}"
                    
                    failed_ids.append(result_id)
                    task = background_db.query(BatchGradingTask).filter(
                        BatchGradingTask.id == batch_task.id
                    ).first()
                    if not task:
                        logger.error(
                            "批量任务记录丢失，中止后台批改: task_id=%s",
                            batch_task.id,
                        )
                        return
                    task.failed_count += 1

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
        
        active_rules = background_db.query(GradingRule).filter(GradingRule.is_active == True).all()
        full_total_score = sum(float(r.max_score or 0.0) for r in active_rules)
        full_sections = {
            r.section_type: {
                "score_deduction": 0,
                "reason": "",
                "suggestion": "",
                "grading_failed": False
            }
            for r in active_rules
        }
        did_fallback_update = False
        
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
            br.updated_at = utc_now()

            background_db.commit()
            logger.info(
                "批量批改结果自动批改完成: %s grading_wall_seconds: %s",
                br.filename,
                grading_result.get("grading_wall_seconds"),
            )

        except Exception as e:
            logger.error(f"批量批改结果自动批改失败: {result_id_capture}", exc_info=True)
            if 'br' in locals() and br:
                br.total_score = full_total_score
                br.improvement_suggestions = f"自动批改失败: {str(e)}（已按满分兜底）"
                br.ai_analysis_json = json.dumps(
                    {"sections": full_sections},
                    ensure_ascii=False
                )
                br.updated_at = utc_now()
                background_db.commit()
                did_fallback_update = True
            if not did_fallback_update:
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

                # 删除文件（仅无关联教师文档时；否则文件随教师文档删除）
                from pathlib import Path
                file_path = Path(batch_result.file_path) if batch_result.file_path else None
                if batch_result.teacher_document_id is None and file_path and file_path.exists():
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
        is_gr = (result.total_score or 0) > 0 or bool(result.ai_analysis_json)
        list_at = (
            (result.updated_at or result.created_at) if is_gr else result.created_at
        )
        results.append({
            "id": result.id,
            "filename": normalize_upload_basename(result.filename),
            "student_name": result.student_name,
            "student_id": result.student_id,
            "course_name": result.course_name,
            "total_score": result.total_score,
            "created_at": list_at.isoformat() if list_at else None,
            "is_graded": is_gr
        })

    return {"results": results}


# ---- AI评分校准配置接口 ----

class CalibrationConfigRequest(BaseModel):
    """校准配置请求"""
    enabled: bool = False
    scaling_factor: float = 1.0
    min_deduction_rate: float = 0.0
    max_score_cap: float = 100.0


@router.get("/calibration-config")
async def get_calibration_config():
    """获取校准配置"""
    from app.config import settings
    return {
        "enabled": settings.GRADING_CALIBRATION_ENABLED,
        "scaling_factor": settings.GRADING_SCORE_SCALING_FACTOR,
        "min_deduction_rate": settings.GRADING_MIN_DEDUCTION_RATE,
        "max_score_cap": settings.GRADING_MAX_SCORE_CAP,
    }


@router.post("/calibration-config")
async def save_calibration_config(config: CalibrationConfigRequest):
    """保存校准配置到 .env 文件"""
    from pathlib import Path
    from app.config import settings
    
    env_path = Path(__file__).parent.parent.parent / ".env"
    
    # 验证参数范围
    if not (0.5 <= config.scaling_factor <= 2.0):
        raise HTTPException(status_code=400, detail="缩放因子必须在 0.5-2.0 之间")
    if not (0 <= config.min_deduction_rate <= 0.3):
        raise HTTPException(status_code=400, detail="最小扣分率必须在 0-0.3 之间")
    if not (80 <= config.max_score_cap <= 100):
        raise HTTPException(status_code=400, detail="最高分上限必须在 80-100 之间")
    
    # 读取现有配置
    lines = []
    if env_path.exists():
        with open(env_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
    
    # 更新或添加配置
    config_map = {
        'GRADING_CALIBRATION_ENABLED': str(config.enabled).lower(),
        'GRADING_SCORE_SCALING_FACTOR': str(config.scaling_factor),
        'GRADING_MIN_DEDUCTION_RATE': str(config.min_deduction_rate),
        'GRADING_MAX_SCORE_CAP': str(config.max_score_cap),
    }
    
    new_lines = []
    found_keys = set()
    
    for line in lines:
        key = line.split('=')[0].strip() if '=' in line else ''
        if key in config_map:
            new_lines.append(f"{key}={config_map[key]}\n")
            found_keys.add(key)
        else:
            new_lines.append(line)
    
    # 添加未找到的配置
    for key, value in config_map.items():
        if key not in found_keys:
            new_lines.append(f"{key}={value}\n")
    
    # 写入文件
    try:
        with open(env_path, 'w', encoding='utf-8') as f:
            f.writelines(new_lines)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"保存配置文件失败: {str(e)}")
    
    # 更新运行时配置
    settings.GRADING_CALIBRATION_ENABLED = config.enabled
    settings.GRADING_SCORE_SCALING_FACTOR = config.scaling_factor
    settings.GRADING_MIN_DEDUCTION_RATE = config.min_deduction_rate
    settings.GRADING_MAX_SCORE_CAP = config.max_score_cap
    
    logger.info(f"校准配置已保存: enabled={config.enabled}, scaling_factor={config.scaling_factor}, "
                f"min_deduction_rate={config.min_deduction_rate}, max_score_cap={config.max_score_cap}")
    
    return {"success": True, "message": "配置保存成功"}
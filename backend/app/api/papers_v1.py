import json
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.history_document import HistoryDocument
from app.api.quick_check import get_cached_history_docs
from app.core.file_processor.processor import FileProcessor
from app.plagiarism.preprocess import DocumentParser
from app.plagiarism.exceptions import PlagiarismPreprocessError
from app.utils.logger import get_logger

logger = get_logger("papers_v1")

router = APIRouter(prefix="/api/v1/papers", tags=["papers-v1"])


def _get_task_key(task_id: str) -> str:
    return f"plagiarism:task:{task_id}"


@router.post("/submit")
async def papers_submit(
    file: UploadFile = File(...),
    max_docs: Optional[int] = None,
    db: Session = Depends(get_db),
):
    if not file.filename or not file.filename.endswith((".doc", ".docx")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="只支持 .doc/.docx")
    file_processor = FileProcessor()
    file_content = await file.read()
    if len(file_content) > 100 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="文件不超过 100MB")
    try:
        parser = DocumentParser()
        sentences = parser.parse_from_bytes(file_content, file.filename, paper_id="", start_from_page=5)
        body = parser.body_sentences(sentences)
        new_text = "\n".join(s.text for s in body) if body else "\n".join(s.text for s in sentences)
    except (PlagiarismPreprocessError, Exception):
        new_text = file_processor.parse_file_content(file_content, file.filename, 5)
    history_docs = get_cached_history_docs(db, max_docs)
    comparison_docs = [
        {"doc_id": doc.id, "filename": doc.filename, "text": doc.text_content or ""}
        for doc in history_docs
    ]
    task_id = str(uuid.uuid4())
    try:
        import redis
        from app.config import settings
        r = redis.from_url(settings.PLAGIARISM_REDIS_URL, decode_responses=True)
        r.hset(_get_task_key(task_id), mapping={"status": "pending", "progress": "0"})
    except Exception as e:
        logger.warning("Redis not available for papers submit: %s", e)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="任务队列不可用")
    try:
        from app.plagiarism.tasks import run_plagiarism_task
        run_plagiarism_task.delay(task_id, new_text, json.dumps(comparison_docs, ensure_ascii=False))
    except Exception as e:
        logger.warning("Celery not available: %s", e)
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="任务队列不可用")
    return {"task_id": task_id}


@router.get("/{task_id}/status")
async def papers_status(task_id: str):
    try:
        import redis
        from app.config import settings
        r = redis.from_url(settings.PLAGIARISM_REDIS_URL, decode_responses=True)
        data = r.hgetall(_get_task_key(task_id))
        if not data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
        return {
            "task_id": task_id,
            "status": data.get("status", "pending"),
            "progress": int(data.get("progress", 0)),
            "message": data.get("message", ""),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="存储不可用")


@router.get("/{task_id}/report")
async def papers_report(task_id: str):
    try:
        import redis
        from app.config import settings
        r = redis.from_url(settings.PLAGIARISM_REDIS_URL, decode_responses=True)
        data = r.hgetall(_get_task_key(task_id))
        if not data:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
        if data.get("status") == "failed":
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=data.get("error", "任务失败"))
        if data.get("status") != "completed":
            raise HTTPException(status_code=status.HTTP_202_ACCEPTED, detail="任务未完成")
        report_str = data.get("report")
        if not report_str:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="报告未生成")
        return json.loads(report_str)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="存储不可用")

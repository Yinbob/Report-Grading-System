"""仅清理 plagiarism_check_tasks：completed/failed 且超过保留时间。不误删其它表。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.plagiarism_task import PlagiarismCheckTask, PlagiarismTaskStatus


def delete_expired_plagiarism_check_tasks(
    db: Session,
    *,
    retention_hours: int,
    now: datetime | None = None,
) -> int:
    """
    删除状态为 completed 或 failed、且 coalesce(updated_at, created_at) 早于 cutoff 的行。

    retention_hours <= 0 时不删除任何行。
    """
    if retention_hours <= 0:
        return 0
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=retention_hours)
    ended = (PlagiarismTaskStatus.COMPLETED, PlagiarismTaskStatus.FAILED)
    ts = func.coalesce(PlagiarismCheckTask.updated_at, PlagiarismCheckTask.created_at)
    n = (
        db.query(PlagiarismCheckTask)
        .filter(
            PlagiarismCheckTask.status.in_(ended),
            ts < cutoff,
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return int(n or 0)

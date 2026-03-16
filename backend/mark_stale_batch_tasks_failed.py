"""
一次性脚本：将超过 30 分钟未更新的 RUNNING 批改任务标记为 FAILED，清理僵死任务。
在 backend 目录下执行: python mark_stale_batch_tasks_failed.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from datetime import datetime, timezone, timedelta
from app.database import SessionLocal
from app.models.batch_task import BatchGradingTask, BatchTaskStatus


def main():
    db = SessionLocal()
    try:
        threshold = datetime.now(timezone.utc) - timedelta(minutes=30)
        stale = (
            db.query(BatchGradingTask)
            .filter(BatchGradingTask.status == BatchTaskStatus.RUNNING)
            .all()
        )
        updated = 0
        for task in stale:
            last = task.updated_at or task.created_at
            if last is None:
                continue
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last < threshold:
                task.status = BatchTaskStatus.FAILED
                task.error_message = (task.error_message or "") + "; 超时未更新，已标记为失败"
                updated += 1
        db.commit()
        print(f"已将 {updated} 个僵死的 RUNNING 任务标记为 FAILED")
    finally:
        db.close()


if __name__ == "__main__":
    main()

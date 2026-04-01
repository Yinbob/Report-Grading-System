import enum
from sqlalchemy import Column, String, Integer, DateTime, Text, Enum
from sqlalchemy.sql import func

from app.database import Base


class PlagiarismTaskStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PlagiarismCheckTask(Base):
    """快检纯大模型查重等异步任务（结果 JSON 存库，临时上传文件执行后删除）"""

    __tablename__ = "plagiarism_check_tasks"

    id = Column(String(36), primary_key=True, index=True)
    mode = Column(String(32), nullable=False, default="llm_only")
    status = Column(
        Enum(PlagiarismTaskStatus),
        default=PlagiarismTaskStatus.PENDING,
        nullable=False,
    )
    progress_percent = Column(Integer, nullable=False, default=0)
    progress_current = Column(Integer, nullable=True)
    progress_total = Column(Integer, nullable=True)
    progress_message = Column(Text, nullable=True)
    temp_file_path = Column(String(1024), nullable=True)
    original_filename = Column(String(512), nullable=True)
    max_docs_param = Column(Integer, nullable=True)
    exclude_doc_id = Column(Integer, nullable=True)
    result_json = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

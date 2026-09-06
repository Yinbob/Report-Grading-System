"""
Batch task model for tracking batch operations
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Enum
from sqlalchemy.orm import relationship
import enum
from app.database import Base, utc_now


class BatchTaskStatus(str, enum.Enum):
    """Batch task status enumeration"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BatchGradingTask(Base):
    """Batch grading task model"""
    __tablename__ = "batch_grading_tasks"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    task_type = Column(String(64), nullable=False, default="batch_auto_grade")  # "batch_auto_grade"
    total_count = Column(Integer, nullable=False)  # 总数量
    completed_count = Column(Integer, default=0)  # 已完成数量
    failed_count = Column(Integer, default=0)  # 失败数量
    status = Column(Enum(BatchTaskStatus), default=BatchTaskStatus.PENDING, nullable=False)
    submission_ids_json = Column(Text)  # JSON array of submission IDs
    failed_submission_ids_json = Column(Text)  # JSON array of failed submission IDs
    error_message = Column(Text)  # 错误信息
    vote_config_json = Column(Text, nullable=True)  # JSON: {"enabled": true, "mode": "same_model", "count": 3, "weights": {...}}
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), onupdate=utc_now)
    completed_at = Column(DateTime(timezone=True))  # 完成时间
    
    # Relationships
    user = relationship("User", backref="batch_tasks")


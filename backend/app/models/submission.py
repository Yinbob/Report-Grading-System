"""
Submission model
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Enum
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import enum
from app.database import Base


class SubmissionStatus(str, enum.Enum):
    """Submission status enumeration"""
    PENDING = "pending"
    SUBMITTED = "submitted"
    GRADED = "graded"
    NEED_REVISION = "need_revision"
    COMPLETED = "completed"


class Submission(Base):
    """Submission model"""
    __tablename__ = "submissions"
    
    id = Column(Integer, primary_key=True, index=True)
    assignment_id = Column(Integer, ForeignKey("assignments.id"), nullable=False, index=True)  # 添加索引
    student_id = Column(Integer, nullable=False, index=True)  # 添加索引
    status = Column(Enum(SubmissionStatus), default=SubmissionStatus.PENDING, nullable=False, index=True)  # 添加索引
    current_version = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    assignment = relationship("Assignment", back_populates="submissions")
    # 已移除 student 关系
    versions = relationship("SubmissionVersion", back_populates="submission", cascade="all, delete-orphan", order_by="SubmissionVersion.version")
    grading_result = relationship("GradingResult", back_populates="submission", uselist=False)


class SubmissionVersion(Base):
    """Submission version model"""
    __tablename__ = "submission_versions"
    
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), nullable=False)
    version = Column(Integer, nullable=False)
    file_path = Column(String, nullable=False)
    file_name = Column(String, nullable=False)
    file_size = Column(Integer)
    metadata_json = Column(Text)  # JSON string of extracted metadata
    similarity_check_json = Column(Text)  # JSON string of similarity check results
    submitted_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    submission = relationship("Submission", back_populates="versions")


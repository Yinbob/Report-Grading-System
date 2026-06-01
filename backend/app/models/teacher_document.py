"""
Teacher Document model for managing review reports uploaded by teachers
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from app.database import Base, utc_now


class TeacherDocument(Base):
    """Teacher document model for managing review reports"""
    __tablename__ = "teacher_documents"
    
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(512), nullable=False, index=True)
    file_path = Column(String(1024), nullable=False)
    file_size = Column(Integer)  # 文件大小（字节）
    
    # 元数据字段
    title = Column(String(512))  # 报告题目
    author = Column(String(128))  # 作者
    page_count = Column(Integer)  # 页数
    word_count = Column(Integer)  # 字数
    course_name = Column(String(256), index=True)  # 课程名称（添加索引用于过滤）
    student_id = Column(String(64))  # 学号（如果有）
    student_name = Column(String(128))  # 学生姓名（如果有）
    
    # 扩展元数据（JSON格式，存储其他自定义字段）
    metadata_json = Column(Text)  # JSON string of additional metadata
    
    # 提取的结构化内容（用于批改）
    structured_content_json = Column(Text)  # JSON string of structured content
    
    # 关联信息
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    
    # 时间戳
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), onupdate=utc_now)
    
    # Relationships
    uploader = relationship("User", foreign_keys=[uploaded_by])
    batch_grading_results = relationship(
        "BatchGradingResult",
        back_populates="teacher_document",
        cascade="all, delete-orphan",
    )


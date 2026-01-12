"""
Teacher Document model for managing review reports uploaded by teachers
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class TeacherDocument(Base):
    """Teacher document model for managing review reports"""
    __tablename__ = "teacher_documents"
    
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, nullable=False, index=True)
    file_path = Column(String, nullable=False)
    file_size = Column(Integer)  # 文件大小（字节）
    
    # 元数据字段
    title = Column(String)  # 报告题目
    author = Column(String)  # 作者
    page_count = Column(Integer)  # 页数
    word_count = Column(Integer)  # 字数
    course_name = Column(String, index=True)  # 课程名称（添加索引用于过滤）
    student_id = Column(String)  # 学号（如果有）
    student_name = Column(String)  # 学生姓名（如果有）
    
    # 扩展元数据（JSON格式，存储其他自定义字段）
    metadata_json = Column(Text)  # JSON string of additional metadata
    
    # 提取的结构化内容（用于批改）
    structured_content_json = Column(Text)  # JSON string of structured content
    
    # 关联信息
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    assignment_id = Column(Integer, ForeignKey("assignments.id"), nullable=True, index=True)  # 可选：关联的作业
    
    # 时间戳
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    uploader = relationship("User", foreign_keys=[uploaded_by])
    assignment = relationship("Assignment", foreign_keys=[assignment_id])


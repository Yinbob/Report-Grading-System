"""
Grading models
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Float, Boolean
from sqlalchemy.orm import relationship
from app.database import Base, utc_now


class GradingRule(Base):
    """Grading rule model"""
    __tablename__ = "grading_rules"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(256), nullable=False)
    description = Column(Text)
    course_name = Column(String(256))
    section_type = Column(String(128))  # e.g., "发展历史", "理论介绍"
    max_score = Column(Float, nullable=False, default=10.0)
    weight = Column(Float, default=1.0)
    priority = Column(Integer, default=0)
    prompt_template = Column(Text, nullable=False)
    is_active = Column(Boolean, default=True)
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), onupdate=utc_now)


class BatchGradingResult(Base):
    """批量上传批改结果模型（不关联submission）"""
    __tablename__ = "batch_grading_results"
    
    id = Column(Integer, primary_key=True, index=True)
    teacher_document_id = Column(
        Integer,
        ForeignKey("teacher_documents.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    filename = Column(String(512), nullable=False)  # 文件名
    file_path = Column(String(1024))  # 文件保存路径（可选）
    file_size = Column(Integer)  # 文件大小
    
    # 从文件名提取的信息
    student_name = Column(String(128))  # 学生姓名（从文件名提取）
    student_id = Column(String(64))  # 学号（从文件名提取）
    course_name = Column(String(256), index=True)  # 课程名称（添加索引用于过滤）
    
    # 批改结果
    grader_id = Column(Integer, ForeignKey("users.id"), nullable=False)  # 批改教师
    total_score = Column(Float, nullable=False, default=0.0, index=True)  # 添加索引用于排序和统计
    overall_comment = Column(Text)
    ai_analysis_json = Column(Text)  # JSON string of AI analysis
    improvement_suggestions = Column(Text)
    
    # 动态评分结果（JSON格式，存储基于规则的评分）
    manual_scores_json = Column(Text)  # JSON string of manual grading scores by section
    
    # 元数据
    metadata_json = Column(Text)  # 文档元数据（JSON格式）
    
    created_at = Column(DateTime(timezone=True), default=utc_now)
    updated_at = Column(DateTime(timezone=True), onupdate=utc_now)
    
    # Relationships
    grader = relationship("User", backref="batch_grading_results")
    teacher_document = relationship(
        "TeacherDocument",
        back_populates="batch_grading_results",
    )


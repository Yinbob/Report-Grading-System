"""
Grading models
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Float, Boolean, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class GradingRule(Base):
    """Grading rule model"""
    __tablename__ = "grading_rules"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(Text)
    course_name = Column(String)
    section_type = Column(String)  # e.g., "发展历史", "理论介绍"
    max_score = Column(Float, nullable=False, default=10.0)
    weight = Column(Float, default=1.0)
    priority = Column(Integer, default=0)
    prompt_template = Column(Text, nullable=False)
    is_active = Column(Boolean, default=True)
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())


class GradingResult(Base):
    """Grading result model"""
    __tablename__ = "grading_results"
    
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("submissions.id"), unique=True, nullable=False)
    grader_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    
    # Scores for 8 indicators
    score_terminology = Column(Float, default=0.0)
    score_history = Column(Float, default=0.0)
    score_theory = Column(Float, default=0.0)
    score_application = Column(Float, default=0.0)
    score_trends = Column(Float, default=0.0)
    score_references = Column(Float, default=0.0)
    score_structure = Column(Float, default=0.0)
    score_language = Column(Float, default=0.0)
    
    total_score = Column(Float, nullable=False, default=0.0, index=True)  # 添加索引用于排序和统计
    overall_comment = Column(Text)
    ai_analysis_json = Column(Text)  # JSON string of AI analysis
    improvement_suggestions = Column(Text)
    confidence_score = Column(Float)  # AI confidence (0-1)
    
    # 动态评分结果（JSON格式，存储基于规则的评分）
    # 格式: {"section_type": {"score": float, "max_score": float, "comment": str, "rule_id": int}, ...}
    manual_scores_json = Column(Text)  # JSON string of manual grading scores by section
    
    is_published = Column(Boolean, default=False, index=True)  # 添加索引用于过滤已发布的成绩
    published_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    submission = relationship("Submission", back_populates="grading_result")
    grader = relationship("User", back_populates="grading_results")
    history = relationship("GradingHistory", back_populates="grading_result", cascade="all, delete-orphan")


class GradingHistory(Base):
    """Grading history model"""
    __tablename__ = "grading_history"
    
    id = Column(Integer, primary_key=True, index=True)
    grading_result_id = Column(Integer, ForeignKey("grading_results.id"), nullable=False)
    action = Column(String, nullable=False)  # e.g., "auto_grade", "manual_adjust", "publish"
    old_score = Column(Float)
    new_score = Column(Float)
    comment = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    
    # Relationships
    grading_result = relationship("GradingResult", back_populates="history")


class BatchGradingResult(Base):
    """批量上传批改结果模型（不关联submission）"""
    __tablename__ = "batch_grading_results"
    
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, nullable=False)  # 文件名
    file_path = Column(String)  # 文件保存路径（可选）
    file_size = Column(Integer)  # 文件大小
    
    # 从文件名提取的信息
    student_name = Column(String)  # 学生姓名（从文件名提取）
    student_id = Column(String)  # 学号（从文件名提取）
    course_name = Column(String, index=True)  # 课程名称（添加索引用于过滤）
    
    # 批改结果
    grader_id = Column(Integer, ForeignKey("users.id"), nullable=False)  # 批改教师
    total_score = Column(Float, nullable=False, default=0.0, index=True)  # 添加索引用于排序和统计
    overall_comment = Column(Text)
    ai_analysis_json = Column(Text)  # JSON string of AI analysis
    improvement_suggestions = Column(Text)
    confidence_score = Column(Float)  # AI confidence (0-1)
    
    # 动态评分结果（JSON格式，存储基于规则的评分）
    manual_scores_json = Column(Text)  # JSON string of manual grading scores by section
    
    # 元数据
    metadata_json = Column(Text)  # 文档元数据（JSON格式）
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    grader = relationship("User", backref="batch_grading_results")


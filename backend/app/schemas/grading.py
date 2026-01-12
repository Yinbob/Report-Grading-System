"""
Grading schemas
"""
from pydantic import BaseModel
from typing import Optional, Dict, Any
from datetime import datetime


class GradingRuleBase(BaseModel):
    """Base grading rule schema"""
    name: str
    description: Optional[str] = None
    course_name: Optional[str] = None
    section_type: str
    max_score: float = 10.0
    weight: float = 1.0
    priority: int = 0
    prompt_template: str


class GradingRuleCreate(GradingRuleBase):
    """Grading rule creation schema"""
    pass


class GradingRuleUpdate(BaseModel):
    """Grading rule update schema"""
    name: Optional[str] = None
    description: Optional[str] = None
    course_name: Optional[str] = None
    section_type: Optional[str] = None
    max_score: Optional[float] = None
    weight: Optional[float] = None
    priority: Optional[int] = None
    prompt_template: Optional[str] = None
    is_active: Optional[bool] = None


class GradingRuleResponse(GradingRuleBase):
    """Grading rule response schema"""
    id: int
    is_active: bool
    created_at: datetime
    
    class Config:
        from_attributes = True


class GradingResultResponse(BaseModel):
    """Grading result response schema"""
    id: int
    submission_id: int
    grader_id: int
    score_terminology: float
    score_history: float
    score_theory: float
    score_application: float
    score_trends: float
    score_references: float
    score_structure: float
    score_language: float
    total_score: float
    overall_comment: Optional[str] = None
    improvement_suggestions: Optional[str] = None
    confidence_score: Optional[float] = None
    manual_scores_json: Optional[str] = None  # 动态评分结果
    is_published: bool
    published_at: Optional[datetime] = None
    created_at: datetime
    
    class Config:
        from_attributes = True


class ManualGradingRequest(BaseModel):
    """Manual grading request schema - supports dynamic rules"""
    # 动态评分项：key为section_type（规则中的章节类型），value为评分信息
    # 格式: {"section_type": {"score": float, "comment": str, "max_score": float, "rule_id": int}, ...}
    scores: Dict[str, Dict[str, Any]]
    overall_comment: str


class BatchGradingResultResponse(BaseModel):
    """批量批改结果响应schema"""
    id: int
    filename: str
    file_path: Optional[str] = None
    file_size: Optional[int] = None
    student_name: Optional[str] = None
    student_id: Optional[str] = None
    course_name: Optional[str] = None
    grader_id: int
    total_score: float
    overall_comment: Optional[str] = None
    ai_analysis_json: Optional[str] = None
    improvement_suggestions: Optional[str] = None
    confidence_score: Optional[float] = None
    manual_scores_json: Optional[str] = None
    metadata_json: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    
    class Config:
        from_attributes = True


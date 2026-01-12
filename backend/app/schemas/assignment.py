"""
Assignment schemas
"""
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import datetime


class AssignmentBase(BaseModel):
    """Base assignment schema"""
    title: str
    description: Optional[str] = None
    course_name: str
    start_time: datetime
    deadline: datetime
    allow_late_submission: bool = False


class AssignmentCreate(AssignmentBase):
    """Assignment creation schema"""
    # 已删除 class_ids 字段
    template_file: Optional[str] = None


class AssignmentUpdate(BaseModel):
    """Assignment update schema"""
    title: Optional[str] = None
    description: Optional[str] = None
    deadline: Optional[datetime] = None
    allow_late_submission: Optional[bool] = None


class AssignmentResponse(AssignmentBase):
    """Assignment response schema"""
    id: int
    is_published: bool
    created_by: int
    created_at: datetime
    updated_at: Optional[datetime] = None
    submission_count: Optional[int] = None
    total_students: Optional[int] = None
    submission: Optional[Dict[str, Any]] = None  # For student's submission info
    
    class Config:
        from_attributes = True


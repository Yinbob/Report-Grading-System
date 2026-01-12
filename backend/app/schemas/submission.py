"""
Submission schemas
"""
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import datetime
from app.models.submission import SubmissionStatus


class SubmissionCreate(BaseModel):
    """Submission creation schema"""
    assignment_id: int


class SubmissionVersionResponse(BaseModel):
    """Submission version response schema"""
    id: int
    version: int
    file_name: str
    file_size: Optional[int] = None
    submitted_at: datetime
    metadata_json: Optional[str] = None
    
    class Config:
        from_attributes = True


class StudentInfo(BaseModel):
    """Student information for submission response"""
    id: int
    name: str
    student_id: Optional[str] = None
    
    class Config:
        from_attributes = True


class AssignmentInfo(BaseModel):
    """Assignment information for submission response"""
    id: int
    title: str
    course_name: str
    
    class Config:
        from_attributes = True


class SubmissionResponse(BaseModel):
    """Submission response schema"""
    id: int
    assignment_id: int
    student_id: int
    status: SubmissionStatus
    current_version: int
    created_at: datetime
    updated_at: Optional[datetime] = None
    versions: List[SubmissionVersionResponse] = []
    student: Optional[StudentInfo] = None
    assignment: Optional[AssignmentInfo] = None
    
    class Config:
        from_attributes = True


class MetadataUpdate(BaseModel):
    """Metadata update schema"""
    student_id: Optional[str] = None
    student_name: Optional[str] = None
    course_name: Optional[str] = None
    assignment_title: Optional[str] = None
    document_title: Optional[str] = None
    # Allow custom fields
    custom_fields: Optional[Dict[str, Any]] = None


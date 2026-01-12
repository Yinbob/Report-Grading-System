"""
Teacher Document schemas
"""
from pydantic import BaseModel
from typing import Optional, Dict, Any
from datetime import datetime


class TeacherDocumentBase(BaseModel):
    """Base schema for teacher document"""
    filename: str
    title: Optional[str] = None
    author: Optional[str] = None
    page_count: Optional[int] = None
    word_count: Optional[int] = None
    course_name: Optional[str] = None
    student_id: Optional[str] = None
    student_name: Optional[str] = None
    assignment_id: Optional[int] = None


class TeacherDocumentCreate(TeacherDocumentBase):
    """Schema for creating teacher document"""
    pass


class TeacherDocumentUpdate(BaseModel):
    """Schema for updating teacher document metadata"""
    title: Optional[str] = None
    author: Optional[str] = None
    page_count: Optional[int] = None
    word_count: Optional[int] = None
    course_name: Optional[str] = None
    student_id: Optional[str] = None
    student_name: Optional[str] = None
    assignment_id: Optional[int] = None
    custom_fields: Optional[Dict[str, Any]] = None


class TeacherDocumentResponse(TeacherDocumentBase):
    """Schema for teacher document response"""
    id: int
    file_path: str
    file_size: Optional[int] = None
    uploaded_by: int
    metadata_json: Optional[str] = None
    structured_content_json: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    
    # 扩展字段
    uploader_name: Optional[str] = None
    
    class Config:
        from_attributes = True


class TeacherDocumentListResponse(BaseModel):
    """Schema for teacher document list response"""
    documents: list[TeacherDocumentResponse]
    total: int


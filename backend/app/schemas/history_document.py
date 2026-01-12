"""
History Document schemas
"""
from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class HistoryDocumentBase(BaseModel):
    """Base schema for history document"""
    filename: str


class HistoryDocumentCreate(HistoryDocumentBase):
    """Schema for creating history document"""
    pass


class HistoryDocumentResponse(HistoryDocumentBase):
    """Schema for history document response"""
    id: int
    file_path: str
    file_size: Optional[int] = None
    uploaded_by: Optional[int] = None
    created_at: datetime
    
    class Config:
        from_attributes = True


class HistoryDocumentListResponse(BaseModel):
    """Schema for history document list response"""
    documents: list[HistoryDocumentResponse]
    total: int


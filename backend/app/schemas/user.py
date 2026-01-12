"""
User schemas
"""
from pydantic import BaseModel, EmailStr
from typing import Optional
from datetime import datetime
from app.models.user import UserRole


class UserBase(BaseModel):
    """Base user schema"""
    username: str
    name: str
    email: Optional[EmailStr] = None
    student_id: Optional[str] = None


class UserCreate(UserBase):
    """User creation schema"""
    password: str
    role: UserRole = UserRole.STUDENT


class UserUpdate(BaseModel):
    """User update schema"""
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    password: Optional[str] = None


class UserResponse(UserBase):
    """User response schema"""
    id: int
    role: UserRole
    is_active: bool
    created_at: datetime
    
    class Config:
        from_attributes = True
        # 确保枚举被序列化为字符串值
        use_enum_values = True


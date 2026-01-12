"""
Comment library model
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class CommentLibrary(Base):
    """Comment library model"""
    __tablename__ = "comment_library"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    category = Column(String, nullable=False)  # e.g., "专业术语", "发展历史", "总体评语"
    content = Column(Text, nullable=False)
    is_public = Column(Boolean, default=False)  # 是否公开给其他教师使用
    usage_count = Column(Integer, default=0)  # 使用次数
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    user = relationship("User", backref="comment_library")


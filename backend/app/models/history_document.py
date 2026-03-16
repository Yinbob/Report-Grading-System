"""
History Document model for quick check functionality
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class HistoryDocument(Base):
    """History document model for similarity checking"""
    __tablename__ = "history_documents"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String, nullable=False, index=True)
    file_path = Column(String, nullable=False)
    text_content = Column(Text)  # 提取的文本内容，用于查重
    file_size = Column(Integer)  # 文件大小（字节）
    uploaded_by = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # 可选：上传用户ID
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)  # 添加索引用于排序查询
    
    # Relationships
    uploader = relationship("User", foreign_keys=[uploaded_by])


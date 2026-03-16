"""
LLM Configuration model for user-specific LLM settings
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.database import Base


class UserLLMConfig(Base):
    """User-specific LLM configuration"""
    __tablename__ = "user_llm_configs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    
    # Configuration name (for user to identify different configs)
    config_name = Column(String, nullable=False, default="默认配置")  # e.g., "DeepSeek配置", "OpenAI配置"
    
    # LLM Configuration
    api_key = Column(String, nullable=False)  # Encrypted in production
    api_base = Column(String, nullable=False, default="https://api.deepseek.com")
    model = Column(String, nullable=False, default="deepseek-chat")
    timeout = Column(Integer, default=60)
    max_retries = Column(Integer, default=3)
    request_interval_seconds = Column(Integer, default=2, nullable=True)
    
    # Provider info (for UI display)
    provider_name = Column(String, default="DeepSeek")  # DeepSeek, OpenAI, etc.
    
    # Status
    is_active = Column(Boolean, default=True)  # Only one config per user can be active
    last_tested_at = Column(DateTime(timezone=True), nullable=True)
    last_test_result = Column(Text, nullable=True)  # Success or error message
    
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    
    # Relationships
    user = relationship("User", backref="llm_configs")


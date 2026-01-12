"""
LLM Configuration schemas
"""
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime


class LLMConfigBase(BaseModel):
    """Base LLM configuration schema"""
    config_name: str = Field(default="默认配置", description="Configuration name for identification")
    api_key: str = Field(..., description="LLM API Key")
    api_base: str = Field(default="https://api.deepseek.com", description="API Base URL")
    model: str = Field(default="deepseek-chat", description="Model name")
    timeout: int = Field(default=60, description="Request timeout in seconds")
    max_retries: int = Field(default=3, description="Maximum retry attempts")
    provider_name: str = Field(default="DeepSeek", description="Provider name for display")


class LLMConfigCreate(LLMConfigBase):
    """Schema for creating LLM configuration"""
    pass


class LLMConfigUpdate(BaseModel):
    """Schema for updating LLM configuration"""
    config_name: Optional[str] = None
    api_key: Optional[str] = None
    api_base: Optional[str] = None
    model: Optional[str] = None
    timeout: Optional[int] = None
    max_retries: Optional[int] = None
    provider_name: Optional[str] = None
    is_active: Optional[bool] = None


class LLMConfigResponse(BaseModel):         
    """Schema for LLM configuration response (with masked API key)"""
    id: int
    user_id: int
    config_name: str
    api_key: Optional[str] = None  # Masked API key (e.g., "••••abcd")
    api_base: str
    model: str
    timeout: int
    max_retries: int
    provider_name: str
    is_active: bool
    last_tested_at: Optional[datetime] = None
    last_test_result: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    
    class Config:
        from_attributes = True


class LLMConfigTestRequest(BaseModel):
    """Schema for testing LLM configuration"""
    api_key: str
    api_base: str
    model: str
    timeout: Optional[int] = 60
    max_retries: Optional[int] = 3


class LLMConfigTestResponse(BaseModel):
    """Schema for LLM configuration test response"""
    success: bool
    message: str
    model_info: Optional[dict] = None


class LLMConfigListResponse(BaseModel):
    """Schema for listing all LLM configurations"""
    configs: List[LLMConfigResponse]
    
    class Config:
        from_attributes = True


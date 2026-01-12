"""
Application configuration settings
"""
from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    """Application settings"""
    
    # Database
    DATABASE_URL: str = "sqlite:///./course_grading.db"
    
    # Security
    SECRET_KEY: str = "your-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24小时
    
    # File Storage
    UPLOAD_DIR: str = "./uploads"
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB
    ASSETS_STORAGE_DIR: str = "./uploads/assets"  # 资源存储目录（图片、表格等）
    
    # LLM Configuration (默认配置，用于批改等功能)
    LLM_API_KEY: Optional[str] = None
    LLM_API_BASE: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT: int = 60
    LLM_MAX_RETRIES: int = 3
    
    # LLM Configuration for Filename Extraction (文件名提取专用配置)
    # 如果未配置，将使用上面的默认配置
    LLM_FILENAME_EXTRACT_API_KEY: Optional[str] = None
    LLM_FILENAME_EXTRACT_API_BASE: Optional[str] = None
    LLM_FILENAME_EXTRACT_MODEL: Optional[str] = None
    LLM_FILENAME_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_FILENAME_EXTRACT_MAX_RETRIES: Optional[int] = None
    
    # LLM Configuration for Rule Extraction (规则提取专用配置)
    # 如果未配置，将使用默认配置
    LLM_RULE_EXTRACT_API_KEY: Optional[str] = None
    LLM_RULE_EXTRACT_API_BASE: Optional[str] = None
    LLM_RULE_EXTRACT_MODEL: Optional[str] = None
    LLM_RULE_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_RULE_EXTRACT_MAX_RETRIES: Optional[int] = None
    
    # CORS
    CORS_ORIGINS: list = ["http://localhost:3000", "http://localhost:5173"]
    
    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FILE: Optional[str] = None  # 如果为None，则使用默认路径
    
    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()


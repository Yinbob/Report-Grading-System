"""
Application configuration settings
"""
import os
from pydantic_settings import BaseSettings
from pydantic import model_validator
from typing import Optional
from pathlib import Path

# 数据库文件：相对 backend 目录的路径，不写死绝对路径
_BACKEND_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DATABASE_URL = f"sqlite:///{(_BACKEND_DIR / 'course_grading.db').as_posix()}"
_DEFAULT_SECRET = "your-secret-key-change-in-production"


class Settings(BaseSettings):
    """Application settings"""
    
    # Database（默认使用 backend/course_grading.db 的绝对路径，不受启动目录影响）
    DATABASE_URL: str = _DEFAULT_DATABASE_URL
    
    # Security
    SECRET_KEY: str = _DEFAULT_SECRET
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24小时
    
    # File Storage（默认使用 backend 下绝对路径）
    UPLOAD_DIR: str = str(_BACKEND_DIR / "uploads")
    MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB
    ASSETS_STORAGE_DIR: str = str(_BACKEND_DIR / "uploads" / "assets")
    
    # LLM Configuration (默认配置，用于批改等功能)
    LLM_API_KEY: Optional[str] = None
    LLM_API_BASE: str = "https://api.deepseek.com"
    LLM_MODEL: str = "deepseek-chat"
    LLM_TIMEOUT: int = 60
    LLM_MAX_RETRIES: int = 3
    LLM_MAX_TOKENS: int = 4096
    LLM_REQUEST_INTERVAL_SECONDS: float = 2.0  # 批改时两次 API 调用之间的最小间隔，用于避免 429
    
    # LLM Configuration for Filename Extraction (文件名提取专用配置)
    # 如果未配置，将使用上面的默认配置
    LLM_FILENAME_EXTRACT_API_KEY: Optional[str] = None
    LLM_FILENAME_EXTRACT_API_BASE: Optional[str] = None
    LLM_FILENAME_EXTRACT_MODEL: Optional[str] = None
    LLM_FILENAME_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_FILENAME_EXTRACT_MAX_RETRIES: Optional[int] = None
    
    # LLM Configuration for Document Extraction (文档内容提取专用配置)
    # 如果未配置，将使用默认配置
    LLM_DOC_EXTRACT_API_KEY: Optional[str] = None
    LLM_DOC_EXTRACT_API_BASE: Optional[str] = None
    LLM_DOC_EXTRACT_MODEL: Optional[str] = None
    LLM_DOC_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_DOC_EXTRACT_MAX_RETRIES: Optional[int] = None

    # LLM Configuration for Rule Extraction (规则提取专用配置)
    # 如果未配置，将使用默认配置
    LLM_RULE_EXTRACT_API_KEY: Optional[str] = None
    LLM_RULE_EXTRACT_API_BASE: Optional[str] = None
    LLM_RULE_EXTRACT_MODEL: Optional[str] = None
    LLM_RULE_EXTRACT_TIMEOUT: Optional[int] = None
    LLM_RULE_EXTRACT_MAX_RETRIES: Optional[int] = None

    
    # Vision Model Configuration (视觉大模型配置，用于图片描述)
    # 如果未配置，将使用默认配置
    VISION_MODEL: str = "gpt-4-vision-preview"  # 支持视觉的模型，如 gpt-4-vision-preview, qwen-vl-plus 等
    
    # CORS（可通过环境变量 CORS_ORIGINS 设置为 JSON 数组覆盖）
    CORS_ORIGINS: list = ["http://localhost:3000", "http://localhost:5173"]
    
    ENVIRONMENT: Optional[str] = None
    
    # Logging
    LOG_LEVEL: str = "DEBUG"
    LOG_FILE: Optional[str] = None  # 如果为None，则使用默认路径
    
    class Config:
        # 确保从 backend 目录加载 .env 文件
        env_file = Path(__file__).parent.parent / ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True

    @model_validator(mode="after")
    def check_secret_in_production(self):
        if os.getenv("ENVIRONMENT") == "production" and self.SECRET_KEY == _DEFAULT_SECRET:
            raise ValueError(
                "生产环境必须设置 SECRET_KEY 环境变量，不可使用默认值"
            )
        return self

    @model_validator(mode="after")
    def normalize_sqlite_database_url(self):
        if "sqlite" not in self.DATABASE_URL:
            return self
        prefix = "sqlite:///"
        if not self.DATABASE_URL.startswith(prefix):
            return self
        path_part = self.DATABASE_URL[len(prefix):]
        if not path_part:
            return self
        path = Path(path_part)
        if not path.is_absolute():
            path = (_BACKEND_DIR / path_part).resolve()
            self.DATABASE_URL = f"sqlite:///{path.as_posix()}"
        return self


settings = Settings()

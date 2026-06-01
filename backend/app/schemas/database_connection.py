from typing import Optional

from pydantic import BaseModel, Field


class DatabaseConnectionPayload(BaseModel):
    """MySQL 连接参数（保存或测试）"""

    connection_name: str = Field(default="", description="连接显示名，仅写入 .env 备注用")
    host: str = Field(default="localhost")
    port: int = Field(default=3306, ge=1, le=65535)
    username: str = Field(default="root")
    password: str = Field(default="")
    database: str = Field(..., min_length=1, description="MySQL 库名，需已 CREATE DATABASE")
    restart_after_save: bool = Field(
        default=False,
        description="为 true 时，在响应返回后尝试用同一解释器与命令行参数重启进程（单机开发用）",
    )


class DatabaseConnectionStatus(BaseModel):
    """当前从运行配置 / .env 解析出的信息（不回传明文密码）"""

    engine: str = Field(description="sqlite | mysql | other")
    connection_name: Optional[str] = None
    host: Optional[str] = None
    port: Optional[int] = None
    username: Optional[str] = None
    database: Optional[str] = None
    database_url_masked: Optional[str] = None


class DatabaseConnectionTestResult(BaseModel):
    ok: bool
    message: str


class DatabaseConnectionSaveResult(BaseModel):
    ok: bool
    message: str
    database_url_masked: Optional[str] = None
    will_restart: bool = False

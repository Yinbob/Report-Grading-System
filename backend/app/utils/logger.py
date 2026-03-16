"""
统一日志系统
"""
import logging
import sys
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional
from app.config import settings


def setup_logger(
    name: str = "app",
    log_level: str = "INFO",
    log_file: Optional[str] = None,
    max_bytes: int = 10 * 1024 * 1024,  # 10MB
    backup_count: int = 5
) -> logging.Logger:
    """
    设置并返回配置好的日志记录器
    
    Args:
        name: 日志记录器名称
        log_level: 日志级别 (DEBUG, INFO, WARNING, ERROR, CRITICAL)
        log_file: 日志文件路径（可选）
        max_bytes: 单个日志文件最大大小
        backup_count: 保留的备份文件数量
    
    Returns:
        配置好的日志记录器
    """
    logger = logging.getLogger(name)
    
    # 避免重复添加处理器
    if logger.handlers:
        return logger
    
    logger.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    
    # 日志格式
    formatter = logging.Formatter(
        fmt='%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    # 控制台处理器 - 输出到终端，每次写入后 flush 避免在 uvicorn 子进程里被缓冲
    class FlushStreamHandler(logging.StreamHandler):
        def emit(self, record):
            super().emit(record)
            if self.stream and hasattr(self.stream, "flush"):
                self.stream.flush()

    console_handler = FlushStreamHandler(sys.stdout)
    # 在Windows上强制使用UTF-8编码避免编码问题
    if hasattr(console_handler.stream, 'reconfigure'):
        try:
            console_handler.stream.reconfigure(encoding='utf-8')
        except Exception:
            pass  # 如果不支持reconfigure，跳过
    # 控制台显示与日志级别相同的日志（从配置的log_level开始）
    console_handler.setLevel(getattr(logging, log_level.upper(), logging.INFO))
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    # 文件处理器（如果指定了日志文件）- 保存到文件
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding='utf-8'
        )
        # 文件记录所有级别的日志（从DEBUG开始）
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    
    return logger


# 创建默认日志记录器（使用配置的 LOG_LEVEL，确保 INFO 的模型输入/输出在终端可见）
default_logger = setup_logger(
    name="course_grading",
    log_level=getattr(settings, "LOG_LEVEL", "INFO"),
    log_file=str(Path(settings.UPLOAD_DIR) / "logs" / "app.log") if hasattr(settings, 'UPLOAD_DIR') else None
)

# 创建专门记录不足规则章节文件的日志记录器
def setup_insufficient_sections_logger() -> logging.Logger:
    """设置专门记录不足规则章节文件的日志记录器"""
    log_file = None
    if hasattr(settings, 'UPLOAD_DIR'):
        log_file = str(Path(settings.UPLOAD_DIR) / "logs" / "insufficient_sections.log")

    return setup_logger(
        name="insufficient_sections",
        log_level="INFO",
        log_file=log_file
    )

# 创建不足规则章节文件记录器
insufficient_sections_logger = setup_insufficient_sections_logger()


def get_logger(name: Optional[str] = None) -> logging.Logger:
    """
    获取日志记录器
    
    Args:
        name: 日志记录器名称，如果为None则返回默认记录器
    
    Returns:
        日志记录器实例
    """
    if name:
        return logging.getLogger(f"course_grading.{name}")
    return default_logger


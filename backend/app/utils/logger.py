"""
统一日志系统
"""
import logging
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from logging.handlers import RotatingFileHandler
from typing import Optional
from app.config import settings

_BACKEND_DIR = Path(__file__).resolve().parents[2]

# 日志 %(asctime)s 统一按中国标准时间（UTC+8）排版，与业务常用时区一致
_CHINA_TZ = timezone(timedelta(hours=8))


class ChinaTimeFormatter(logging.Formatter):
    """将 record.created（Unix 时间戳）格式化为东八区墙上时间。"""

    def formatTime(self, record: logging.LogRecord, datefmt: Optional[str] = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=timezone.utc).astimezone(_CHINA_TZ)
        return dt.strftime(datefmt or "%Y-%m-%d %H:%M:%S")


def _resolve_upload_base() -> Path:
    p = Path(settings.UPLOAD_DIR)
    if not p.is_absolute():
        p = (_BACKEND_DIR / p).resolve()
    return p.resolve()


def _resolve_default_app_log_path() -> Path:
    if settings.LOG_FILE:
        lp = Path(settings.LOG_FILE)
        if not lp.is_absolute():
            lp = (_BACKEND_DIR / lp).resolve()
        else:
            lp = lp.resolve()
        return lp
    return _resolve_upload_base() / "logs" / "app.log"


class FlushRotatingFileHandler(RotatingFileHandler):
    """每次写入后 flush，避免 Windows/缓冲导致「文件一直为空或很久不更新」。"""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        self.flush()


def _log_formatter() -> logging.Formatter:
    return ChinaTimeFormatter(
        fmt='%(asctime)s - %(name)s - %(levelname)s - %(filename)s:%(lineno)d - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )


def _logger_has_file_handler(logger: logging.Logger, resolved_path: Path) -> bool:
    for h in logger.handlers:
        if isinstance(h, logging.FileHandler):
            try:
                if Path(h.baseFilename).resolve() == resolved_path:
                    return True
            except (OSError, ValueError, TypeError):
                continue
    return False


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
    formatter = _log_formatter()
    level = getattr(logging, log_level.upper(), logging.INFO)

    if not logger.handlers:
        logger.setLevel(level)

        class FlushStreamHandler(logging.StreamHandler):
            def emit(self, record):
                super().emit(record)
                if self.stream and hasattr(self.stream, "flush"):
                    self.stream.flush()

        console_handler = FlushStreamHandler(sys.stdout)
        if hasattr(console_handler.stream, 'reconfigure'):
            try:
                console_handler.stream.reconfigure(encoding='utf-8')
            except Exception:
                pass
        console_handler.setLevel(level)
        console_handler.setFormatter(formatter)
        logger.addHandler(console_handler)
    else:
        logger.setLevel(level)

    if log_file:
        log_path = Path(log_file).resolve()
        if not _logger_has_file_handler(logger, log_path):
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                file_handler = FlushRotatingFileHandler(
                    str(log_path),
                    maxBytes=max_bytes,
                    backupCount=backup_count,
                    encoding='utf-8',
                )
                file_handler.setLevel(logging.DEBUG)
                file_handler.setFormatter(formatter)
                logger.addHandler(file_handler)
            except OSError as e:
                print(f"警告: 无法写入日志文件 {log_path}: {e}", file=sys.stderr)

    return logger


# 创建默认日志记录器（使用配置的 LOG_LEVEL，确保 INFO 的模型输入/输出在终端可见）
APP_LOG_FILE_PATH = str(_resolve_default_app_log_path())
default_logger = setup_logger(
    name="course_grading",
    log_level=getattr(settings, "LOG_LEVEL", "INFO"),
    log_file=APP_LOG_FILE_PATH,
)


def ensure_course_grading_file_log() -> None:
    """若文件 handler 未挂上（import/uvicorn 顺序等），补挂到 course_grading。"""
    log = logging.getLogger("course_grading")
    path = _resolve_default_app_log_path().resolve()
    if _logger_has_file_handler(log, path):
        return
    setup_logger(
        name="course_grading",
        log_level=getattr(settings, "LOG_LEVEL", "INFO"),
        log_file=str(path),
    )


# 创建专门记录不足规则章节文件的日志记录器
def setup_insufficient_sections_logger() -> logging.Logger:
    """设置专门记录不足规则章节文件的日志记录器"""
    log_file = str(_resolve_upload_base() / "logs" / "insufficient_sections.log")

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
        child = logging.getLogger(f"course_grading.{name}")
        child.propagate = True
        return child
    return default_logger


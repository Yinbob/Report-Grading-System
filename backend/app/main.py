"""
Main FastAPI application
"""
import sys
import asyncio
from contextlib import asynccontextmanager

# 应用加载时即设置行缓冲，保证 uvicorn 子进程里日志也能及时输出到终端
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from app.config import settings
from app.database import SessionLocal
import app.models.plagiarism_task  # noqa: F401 注册 plagiarism_check_tasks 表
import app.models.paper_fingerprint  # noqa: F401 注册 paper_fingerprints 表（不依赖指纹索引链导入）
from app.api import submissions, grading, rules, analytics, files, document_preview, llm_config, audit_logs, history_docs, quick_check, export, batch, papers_v1, tools_chat, database_connection
from app.api.grading import mark_stale_batch_tasks
from app.plagiarism.expired_task_cleanup import delete_expired_plagiarism_check_tasks
from app.core.llm_integration.client import close_shared_httpx_client
from app.utils.logger import get_logger, APP_LOG_FILE_PATH, ensure_course_grading_file_log
from app.utils.exceptions import BaseAppException
from app.utils.error_handler import (
    handle_app_exception,
    handle_validation_exception,
    handle_http_exception,
    handle_generic_exception,
)

# 初始化日志（再挂一次文件 handler，避免 uvicorn 子进程 / 导入顺序导致不落盘）
ensure_course_grading_file_log()
logger = get_logger("main")
logger.info("Starting Course Grading System...")
_db_url = settings.DATABASE_URL
if _db_url and "@" in _db_url:
    _parts = _db_url.split("@", 1)
    logger.info(f"Database: {_parts[0].split('//')[0]}//***@{_parts[1] if len(_parts) > 1 else '***'}")
else:
    logger.info(f"Database URL configured: {bool(_db_url)}")
logger.info(f"Log level: {settings.LOG_LEVEL}")
logger.info("Log file: %s", APP_LOG_FILE_PATH)


def _sync_stale_batch_tasks_cleanup() -> int:
    db = SessionLocal()
    try:
        return mark_stale_batch_tasks(db, older_than_minutes=30)
    finally:
        db.close()


async def _stale_batch_tasks_loop(interval_seconds: int = 300):
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            n = await loop.run_in_executor(None, _sync_stale_batch_tasks_cleanup)
            if n > 0:
                logger.info("僵死任务清理: 已将 %s 个未结束的批改任务标记为 FAILED", n)
        except Exception as e:
            logger.warning("僵死批改任务清理失败: %s", e)


def _sync_plagiarism_task_retention_cleanup() -> int:
    hours = int(getattr(settings, "PLAGIARISM_TASK_RETENTION_HOURS", 24) or 0)
    if hours <= 0:
        return 0
    db = SessionLocal()
    try:
        return delete_expired_plagiarism_check_tasks(db, retention_hours=hours)
    finally:
        db.close()


async def _plagiarism_task_retention_loop(interval_seconds: int):
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            n = await loop.run_in_executor(None, _sync_plagiarism_task_retention_cleanup)
            if n > 0:
                logger.info(
                    "查重异步任务过期清理: 已从 plagiarism_check_tasks 删除 %s 行（仅 completed/failed，见 PLAGIARISM_TASK_RETENTION_HOURS）",
                    n,
                )
        except Exception as e:
            logger.warning("查重异步任务过期清理失败: %s", e)


def _ensure_orm_tables() -> None:
    """每个 worker 启动时补建缺失表（uvicorn --reload 子进程不会重跑 run.py 里的 alembic）。"""
    from app.database import Base, engine

    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_course_grading_file_log()
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _ensure_orm_tables)
        logger.info("数据库表结构已检查/创建（create_all）")
    except Exception as e:
        logger.exception("启动时 create_all 失败: %s", e)
    stale_task = asyncio.create_task(_stale_batch_tasks_loop(300))
    logger.info("后台僵死批改任务清理已启动，每 5 分钟检查一次")
    _plagiarism_cleanup_interval = max(
        60, int(getattr(settings, "PLAGIARISM_TASK_CLEANUP_INTERVAL_SECONDS", 3600) or 3600)
    )
    plagiarism_retention_task = asyncio.create_task(
        _plagiarism_task_retention_loop(_plagiarism_cleanup_interval)
    )
    _rh = int(getattr(settings, "PLAGIARISM_TASK_RETENTION_HOURS", 24) or 0)
    if _rh > 0:
        logger.info(
            "后台查重异步任务过期清理已启动，每 %s 秒执行一次，保留 completed/failed 共 %s 小时",
            _plagiarism_cleanup_interval,
            _rh,
        )
    else:
        logger.info(
            "PLAGIARISM_TASK_RETENTION_HOURS=0，查重异步任务过期清理循环已启动但不会删除任何行"
        )
    yield
    stale_task.cancel()
    plagiarism_retention_task.cancel()
    try:
        await stale_task
    except asyncio.CancelledError:
        pass
    try:
        await plagiarism_retention_task
    except asyncio.CancelledError:
        pass
    try:
        await close_shared_httpx_client()
    except Exception as e:
        logger.warning("关闭共享 LLM HTTP client 失败: %s", e)


app = FastAPI(
    title="Course Grading System",
    description="基于大模型的综述报告批改系统",
    version="1.0.0",
    lifespan=lifespan
)

# 注册异常处理器
@app.exception_handler(BaseAppException)
async def app_exception_handler(request: Request, exc: BaseAppException):
    """处理自定义应用异常"""
    return await handle_app_exception(request, exc)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """请求验证异常处理器"""
    return await handle_validation_exception(request, exc)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return await handle_http_exception(request, exc)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """全局异常处理器，捕获所有未处理的异常"""
    return await handle_generic_exception(request, exc)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_request_status_and_size(request: Request, call_next):
    """调试用：输出请求方法、路径、状态码、响应大小(如 200 0.5k / 200k)"""
    response = await call_next(request)
    cl = response.headers.get("content-length")
    if cl:
        try:
            n = int(cl)
            if n >= 1024:
                size_str = f"{n / 1024:.1f}k"
            else:
                size_str = f"{n}B"
        except ValueError:
            size_str = "-"
    else:
        size_str = "-"
    logger.info("[请求] %s %s -> %s %s", request.method, request.url.path, response.status_code, size_str)
    return response

# Include routers
app.include_router(submissions.router)
app.include_router(grading.router)
app.include_router(rules.router)
app.include_router(analytics.router)
app.include_router(files.router)
app.include_router(document_preview.router)
app.include_router(llm_config.router)
app.include_router(audit_logs.router)
app.include_router(history_docs.router)
app.include_router(quick_check.router)
app.include_router(export.router)
app.include_router(batch.router)
app.include_router(papers_v1.router)
app.include_router(tools_chat.router)
app.include_router(database_connection.router)


@app.get("/")
async def root():
    """Root endpoint"""
    logger.info("Root endpoint accessed")
    return {
        "message": "Course Grading System API",
        "version": "1.0.0"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    logger.info("Health check endpoint accessed")
    return {"status": "healthy"}


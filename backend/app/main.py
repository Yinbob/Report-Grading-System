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

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from app.config import settings
from app.database import engine, Base, SessionLocal
import app.models.plagiarism_task  # noqa: F401 注册 plagiarism_check_tasks 表
from app.api import assignments, submissions, grading, rules, analytics, files, document_preview, llm_config, audit_logs, similarity, history_docs, quick_check, export, batch, papers_v1
from app.api.grading import mark_stale_batch_tasks
from app.utils.logger import get_logger
from app.utils.exceptions import BaseAppException
from app.utils.error_handler import (
    handle_app_exception,
    handle_validation_exception,
    handle_generic_exception
)

# 初始化日志
logger = get_logger("main")
logger.info("Starting Course Grading System...")
_db_url = settings.DATABASE_URL
if _db_url and "@" in _db_url:
    _parts = _db_url.split("@", 1)
    logger.info(f"Database: {_parts[0].split('//')[0]}//***@{_parts[1] if len(_parts) > 1 else '***'}")
else:
    logger.info(f"Database URL configured: {bool(_db_url)}")
logger.info(f"Log level: {settings.LOG_LEVEL}")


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    stale_task = asyncio.create_task(_stale_batch_tasks_loop(300))
    logger.info("后台僵死批改任务清理已启动，每 5 分钟检查一次")
    yield
    stale_task.cancel()
    try:
        await stale_task
    except asyncio.CancelledError:
        pass


# Create database tables
logger.info("Creating database tables...")
Base.metadata.create_all(bind=engine)
logger.info("Database tables created successfully")

def _drop_comment_library_table():
    from sqlalchemy import text
    try:
        with engine.connect() as conn:
            if "sqlite" in str(engine.url):
                conn.execute(text("DROP TABLE IF EXISTS comment_library"))
                conn.commit()
                logger.info("已删除表 comment_library（评语库已移除）")
    except Exception as e:
        logger.warning("删除 comment_library 表时出错: %s", e)

_drop_comment_library_table()

def _ensure_llm_config_rate_limit_column():
    from sqlalchemy import text
    try:
        with engine.connect() as conn:
            if "sqlite" in str(engine.url):
                r = conn.execute(text("PRAGMA table_info(user_llm_configs)"))
                cols = [row[1] for row in r]
                if "request_interval_seconds" in cols:
                    pass
                else:
                    conn.execute(text("ALTER TABLE user_llm_configs ADD COLUMN request_interval_seconds INTEGER DEFAULT 2"))
                    conn.commit()
                    logger.info("已添加列 user_llm_configs.request_interval_seconds")
    except Exception as e:
        logger.warning("检查/添加 LLM 配置列时出错: %s", e)

_ensure_llm_config_rate_limit_column()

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
app.include_router(assignments.router)
app.include_router(submissions.router)
app.include_router(grading.router)
app.include_router(rules.router)
app.include_router(analytics.router)
app.include_router(files.router)
app.include_router(document_preview.router)
app.include_router(llm_config.router)
app.include_router(audit_logs.router)
app.include_router(similarity.router)
app.include_router(history_docs.router)
app.include_router(quick_check.router)
app.include_router(export.router)
app.include_router(batch.router)
app.include_router(papers_v1.router)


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


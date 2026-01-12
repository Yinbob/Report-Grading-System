"""
Main FastAPI application
"""
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from app.config import settings
from app.database import engine, Base
from app.api import assignments, submissions, grading, rules, analytics, files, document_preview, llm_config, comment_library, audit_logs, similarity, history_docs, quick_check, export, batch
from app.utils.logger import get_logger
from app.utils.exceptions import BaseAppException
from app.utils.error_handler import (
    handle_app_exception,
    handle_validation_exception,
    handle_generic_exception
)

# 初始化日志
logger = get_logger("main")

# Create database tables
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Course Grading System",
    description="基于大模型的综述报告批改系统",
    version="1.0.0"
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

# Include routers
app.include_router(assignments.router)
app.include_router(submissions.router)
app.include_router(grading.router)
app.include_router(rules.router)
app.include_router(analytics.router)
app.include_router(files.router)
app.include_router(document_preview.router)
app.include_router(llm_config.router)
app.include_router(comment_library.router)
app.include_router(audit_logs.router)
app.include_router(similarity.router)
app.include_router(history_docs.router)
app.include_router(quick_check.router)
app.include_router(export.router)
app.include_router(batch.router)


@app.get("/")
async def root():
    """Root endpoint"""
    return {
        "message": "Course Grading System API",
        "version": "1.0.0"
    }


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy"}


"""
统一错误处理工具
"""
import traceback
from typing import Any, Optional
from fastapi import Request, status, HTTPException
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from app.utils.exceptions import BaseAppException, to_http_exception
from app.utils.logger import get_logger

logger = get_logger("error_handler")


def _http_exception_message(detail: Any) -> str:
    if detail is None:
        return "请求无法完成"
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict):
                parts.append(str(item.get("msg", item)))
            else:
                parts.append(str(item))
        return "; ".join(parts) if parts else "请求无法完成"
    if isinstance(detail, dict):
        return str(detail.get("message", detail))
    return str(detail)


def create_error_response(
    message: str,
    error_code: Optional[str] = None,
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    details: Optional[dict] = None,
    include_traceback: bool = False
) -> JSONResponse:
    """
    创建统一的错误响应
    
    Args:
        message: 错误消息
        error_code: 错误代码
        status_code: HTTP状态码
        details: 详细信息
        include_traceback: 是否包含堆栈跟踪（仅开发环境）
    
    Returns:
        JSONResponse实例
    """
    response_data = {
        "error": {
            "message": message,
            "code": error_code or "INTERNAL_ERROR"
        }
    }
    
    if details:
        response_data["error"]["details"] = details
    
    # 仅在开发环境包含堆栈跟踪
    if include_traceback:
        import os
        if os.getenv("ENVIRONMENT", "production") == "development":
            response_data["error"]["traceback"] = traceback.format_exc()
    
    return JSONResponse(
        status_code=status_code,
        content=response_data
    )


async def handle_app_exception(request: Request, exc: BaseAppException) -> JSONResponse:
    """处理自定义应用异常"""
    logger.error(
        f"应用异常: {exc.message}",
        extra={
            "error_code": exc.error_code,
            "details": exc.details,
            "path": request.url.path,
            "method": request.method
        },
        exc_info=True
    )
    
    http_exc = to_http_exception(exc)
    return create_error_response(
        message=exc.message,
        error_code=exc.error_code,
        status_code=http_exc.status_code,
        details=exc.details
    )


async def handle_validation_exception(
    request: Request,
    exc: RequestValidationError
) -> JSONResponse:
    """处理请求验证异常"""
    logger.warning(
        f"请求验证失败: {exc.errors()}",
        extra={
            "path": request.url.path,
            "method": request.method
        }
    )
    
    simplified = []
    for e in exc.errors():
        loc = e.get("loc", [])
        field = loc[-1] if isinstance(loc, (list, tuple)) and loc else "body"
        simplified.append({"field": str(field), "message": e.get("msg", "无效")})
    
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "error": {
                "message": "请求参数验证失败",
                "code": "VALIDATION_ERROR",
                "details": simplified
            }
        }
    )


async def handle_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
    """与路由中 raise HTTPException 对齐，避免被通用 Exception 处理器兜底。"""
    if exc.status_code >= 500:
        logger.error(
            "HTTP %s: %s",
            exc.status_code,
            exc.detail,
            extra={"path": request.url.path, "method": request.method},
        )
    return create_error_response(
        message=_http_exception_message(exc.detail),
        error_code=f"HTTP_{exc.status_code}",
        status_code=exc.status_code,
    )


async def handle_generic_exception(request: Request, exc: Exception) -> JSONResponse:
    """处理通用异常"""
    error_trace = traceback.format_exc()
    logger.error(
        f"未处理的异常: {str(exc)}",
        extra={
            "path": request.url.path,
            "method": request.method,
            "traceback": error_trace
        },
        exc_info=True
    )
    
    return create_error_response(
        message="服务器内部错误",
        error_code="INTERNAL_SERVER_ERROR",
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        include_traceback=True
    )


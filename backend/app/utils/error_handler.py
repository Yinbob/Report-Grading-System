"""
统一错误处理工具
"""
import traceback
from typing import Optional
from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from app.utils.exceptions import BaseAppException, to_http_exception
from app.utils.logger import get_logger

logger = get_logger("error_handler")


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


async def handle_generic_exception(request: Request, exc: Exception) -> JSONResponse:
    """处理通用异常"""
    from fastapi import HTTPException
    
    # HTTPException应该被正常处理
    if isinstance(exc, HTTPException):
        raise exc
    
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


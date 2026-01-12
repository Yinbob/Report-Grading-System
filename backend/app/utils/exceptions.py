"""
自定义异常类
"""
from fastapi import HTTPException, status
from typing import Optional, Dict, Any


class BaseAppException(Exception):
    """应用基础异常类"""
    
    def __init__(
        self,
        message: str,
        error_code: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ):
        self.message = message
        self.error_code = error_code
        self.details = details or {}
        super().__init__(self.message)


class BusinessException(BaseAppException):
    """业务逻辑异常"""
    pass


class ValidationException(BaseAppException):
    """数据验证异常"""
    pass


class NotFoundException(BaseAppException):
    """资源未找到异常"""
    pass


class PermissionException(BaseAppException):
    """权限异常"""
    pass


class LLMException(BaseAppException):
    """大模型API调用异常"""
    pass


class DatabaseException(BaseAppException):
    """数据库操作异常"""
    pass


class FileProcessingException(BaseAppException):
    """文件处理异常"""
    pass


def to_http_exception(
    exc: BaseAppException,
    status_code: Optional[int] = None
) -> HTTPException:
    """
    将自定义异常转换为HTTPException
    
    Args:
        exc: 自定义异常实例
        status_code: HTTP状态码，如果为None则根据异常类型自动判断
    
    Returns:
        HTTPException实例
    """
    if status_code is None:
        # 根据异常类型自动判断状态码
        if isinstance(exc, NotFoundException):
            status_code = status.HTTP_404_NOT_FOUND
        elif isinstance(exc, PermissionException):
            status_code = status.HTTP_403_FORBIDDEN
        elif isinstance(exc, ValidationException):
            status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
        elif isinstance(exc, BusinessException):
            status_code = status.HTTP_400_BAD_REQUEST
        else:
            status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    
    detail = {
        "message": exc.message,
        "error_code": exc.error_code,
        "details": exc.details
    }
    
    return HTTPException(status_code=status_code, detail=detail)


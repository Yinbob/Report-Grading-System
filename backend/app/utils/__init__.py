# Utility functions
from app.utils.logger import get_logger, setup_logger
from app.utils.exceptions import (
    BaseAppException,
    BusinessException,
    ValidationException,
    NotFoundException,
    PermissionException,
    LLMException,
    DatabaseException,
    FileProcessingException,
    to_http_exception
)
from app.utils.error_handler import (
    create_error_response,
    handle_app_exception,
    handle_validation_exception,
    handle_generic_exception
)
from app.utils.common import (
    safe_get_attr,
    format_error_message,
    paginate_query,
    to_dict,
    validate_required_fields,
    safe_int,
    safe_float
)
from app.utils.path_validator import (
    validate_file_path,
    safe_read_file
)

__all__ = [
    # Logger
    "get_logger",
    "setup_logger",
    # Exceptions
    "BaseAppException",
    "BusinessException",
    "ValidationException",
    "NotFoundException",
    "PermissionException",
    "LLMException",
    "DatabaseException",
    "FileProcessingException",
    "to_http_exception",
    # Error handlers
    "create_error_response",
    "handle_app_exception",
    "handle_validation_exception",
    "handle_generic_exception",
    # Common utilities
    "safe_get_attr",
    "format_error_message",
    "paginate_query",
    "to_dict",
    "validate_required_fields",
    "safe_int",
    "safe_float",
    # Path validation
    "validate_file_path",
    "safe_read_file",
]


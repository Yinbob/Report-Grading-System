"""
公共工具函数
"""
from typing import Optional, Dict, Any, List, Union
from sqlalchemy.orm import Session
from sqlalchemy import inspect
from app.utils.logger import get_logger

logger = get_logger("common")


def safe_get_attr(obj: Any, attr: str, default: Any = None) -> Any:
    """
    安全获取对象属性
    
    Args:
        obj: 对象
        attr: 属性名
        default: 默认值
    
    Returns:
        属性值或默认值
    """
    try:
        return getattr(obj, attr, default)
    except AttributeError:
        return default


def format_error_message(error: Exception, include_traceback: bool = False) -> str:
    """
    格式化错误消息
    
    Args:
        error: 异常对象
        include_traceback: 是否包含堆栈跟踪
    
    Returns:
        格式化的错误消息
    """
    import traceback
    
    message = str(error)
    if include_traceback:
        message += f"\n{traceback.format_exc()}"
    
    return message


def paginate_query(query, page: int = 1, page_size: int = 20):
    """
    分页查询辅助函数
    
    Args:
        query: SQLAlchemy查询对象
        page: 页码（从1开始）
        page_size: 每页大小
    
    Returns:
        (items, total_count) 元组
    """
    total = query.count()
    offset = (page - 1) * page_size
    items = query.offset(offset).limit(page_size).all()
    
    return items, total


def to_dict(obj: Any, exclude: Optional[List[str]] = None) -> Dict[str, Any]:
    """
    将SQLAlchemy模型对象转换为字典
    
    Args:
        obj: SQLAlchemy模型对象
        exclude: 要排除的字段列表
    
    Returns:
        字典对象
    """
    if obj is None:
        return {}
    
    exclude = exclude or []
    
    if hasattr(obj, '__dict__'):
        result = {}
        for key, value in obj.__dict__.items():
            if not key.startswith('_') and key not in exclude:
                # 处理日期时间对象
                if hasattr(value, 'isoformat'):
                    result[key] = value.isoformat()
                else:
                    result[key] = value
        return result
    
    # 如果是SQLAlchemy模型
    if hasattr(obj, '__table__'):
        result = {}
        for column in obj.__table__.columns:
            if column.name not in exclude:
                value = getattr(obj, column.name, None)
                if hasattr(value, 'isoformat'):
                    result[column.name] = value.isoformat()
                else:
                    result[column.name] = value
        return result
    
    return {}


def validate_required_fields(data: Dict[str, Any], required_fields: List[str]) -> List[str]:
    """
    验证必需字段
    
    Args:
        data: 数据字典
        required_fields: 必需字段列表
    
    Returns:
        缺失字段列表（如果为空则表示验证通过）
    """
    missing_fields = []
    for field in required_fields:
        if field not in data or data[field] is None:
            missing_fields.append(field)
    return missing_fields


def safe_int(value: Any, default: int = 0) -> int:
    """
    安全转换为整数
    
    Args:
        value: 要转换的值
        default: 默认值
    
    Returns:
        整数值
    """
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


def safe_float(value: Any, default: float = 0.0) -> float:
    """
    安全转换为浮点数
    
    Args:
        value: 要转换的值
        default: 默认值
    
    Returns:
        浮点数值
    """
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def safe_json_loads(
    json_str: Optional[str], 
    default: Optional[Union[Dict, list]] = None
) -> Union[Dict, list]:
    """
    安全解析JSON字符串
    
    Args:
        json_str: JSON字符串
        default: 默认值（如果解析失败）
    
    Returns:
        解析后的对象（字典或列表）
    """
    import json
    
    if default is None:
        default = {}
    if not json_str:
        return default
    try:
        return json.loads(json_str)
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        logger.warning(f"JSON解析失败: {str(e)}")
        return default


def safe_json_dumps(obj: Any, ensure_ascii: bool = False) -> str:
    """
    安全序列化JSON对象
    
    Args:
        obj: 要序列化的对象
        ensure_ascii: 是否确保ASCII编码
    
    Returns:
        JSON字符串
    """
    import json
    
    try:
        return json.dumps(obj, ensure_ascii=ensure_ascii)
    except (TypeError, ValueError) as e:
        logger.error(f"JSON序列化失败: {str(e)}")
        return "{}"

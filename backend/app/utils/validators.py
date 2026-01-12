"""
文件验证工具函数
"""
from pathlib import Path
from typing import Tuple, Optional
from app.utils.logger import get_logger

logger = get_logger("validators")


def validate_file_upload(
    filename: str, 
    file_size: int,
    max_size: int = 10 * 1024 * 1024,  # 10MB
    allowed_extensions: Tuple[str, ...] = ('.docx', '.doc')
) -> Tuple[bool, Optional[str]]:
    """
    验证文件上传
    
    Args:
        filename: 文件名
        file_size: 文件大小（字节）
        max_size: 最大文件大小（字节）
        allowed_extensions: 允许的文件扩展名
    
    Returns:
        (是否有效, 错误消息)
    """
    if not filename:
        return False, "文件名为空"
    
    # 检查扩展名
    file_ext = Path(filename).suffix.lower()
    if file_ext not in allowed_extensions:
        return False, f"不支持的文件格式，仅支持: {', '.join(allowed_extensions)}"
    
    # 检查文件大小
    if file_size > max_size:
        max_size_mb = max_size / 1024 / 1024
        return False, f"文件大小超过限制 ({max_size_mb:.1f}MB)"
    
    # 检查文件名长度
    if len(filename) > 255:
        return False, "文件名过长（超过255字符）"
    
    # 检查恶意文件名
    dangerous_chars = ['..', '/', '\\', '\x00']
    if any(char in filename for char in dangerous_chars):
        return False, "文件名包含非法字符"
    
    return True, None


def sanitize_filename(filename: str) -> str:
    """
    清理文件名，移除路径分隔符和非法字符
    
    Args:
        filename: 原始文件名
    
    Returns:
        清理后的文件名
    """
    import re
    import os
    
    if not filename:
        return "unnamed_file.docx"
    
    # 如果文件名包含路径，只取最后一部分
    safe_filename = os.path.basename(filename)
    
    # 移除非法字符
    safe_filename = re.sub(r'[<>:"/\\|?*]', '_', safe_filename)
    
    # 确保有扩展名
    if not safe_filename.endswith(('.docx', '.doc', '.pdf')):
        safe_filename += '.docx'
    
    return safe_filename


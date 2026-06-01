"""
文件路径验证工具，防止路径遍历攻击
"""
import tempfile
from pathlib import Path
from typing import Optional
from app.config import settings
from app.utils.exceptions import FileProcessingException


def validate_file_path(file_path: str, allowed_base_dir: Optional[str] = None) -> Path:
    """
    验证文件路径是否安全，防止路径遍历攻击
    
    Args:
        file_path: 要验证的文件路径
        allowed_base_dir: 允许的基础目录，如果为None则使用UPLOAD_DIR
        
    Returns:
        规范化后的Path对象
        
    Raises:
        FileProcessingException: 如果路径不安全或不在允许的目录内
    """
    if not file_path:
        raise FileProcessingException("文件路径为空")
    
    path_obj = Path(file_path)
    if allowed_base_dir is not None:
        base_dir = Path(allowed_base_dir).resolve()
        normalized_path = (base_dir / path_obj).resolve() if not path_obj.is_absolute() else path_obj.resolve()
    else:
        base_dir_upload = Path(settings.UPLOAD_DIR).resolve()
        temp_dir = Path(tempfile.gettempdir()).resolve()
        if path_obj.is_absolute():
            normalized_path = path_obj.resolve()
        else:
            candidate_cwd = path_obj.resolve()
            try:
                candidate_cwd.relative_to(base_dir_upload)
                normalized_path = candidate_cwd
            except ValueError:
                normalized_path = (base_dir_upload / path_obj).resolve()
        try:
            normalized_path.relative_to(temp_dir)
            base_dir = temp_dir
        except ValueError:
            base_dir = base_dir_upload
    
    if not base_dir.exists():
        raise FileProcessingException(f"基础目录不存在: {base_dir}")
    
    try:
        normalized_path.relative_to(base_dir)
    except ValueError:
        raise FileProcessingException(
            f"文件路径不安全: 路径 '{file_path}' 不在允许的目录 '{base_dir}' 内"
        )
    
    return normalized_path


def safe_read_file(file_path: str, allowed_base_dir: Optional[str] = None) -> bytes:
    """
    安全地读取文件，包含路径验证和存在性检查
    
    Args:
        file_path: 文件路径
        allowed_base_dir: 允许的基础目录
        
    Returns:
        文件内容的字节
        
    Raises:
        FileProcessingException: 如果路径不安全、文件不存在或读取失败
    """
    # 验证路径
    validated_path = validate_file_path(file_path, allowed_base_dir)
    
    # 检查文件是否存在
    if not validated_path.exists():
        raise FileProcessingException(f"文件不存在: {validated_path}")
    
    # 检查是否为文件（不是目录）
    if not validated_path.is_file():
        raise FileProcessingException(f"路径不是文件: {validated_path}")
    
    # 读取文件
    try:
        with open(validated_path, 'rb') as f:
            return f.read()
    except IOError as e:
        raise FileProcessingException(f"读取文件失败: {str(e)}")
    except Exception as e:
        raise FileProcessingException(f"文件读取异常: {str(e)}")


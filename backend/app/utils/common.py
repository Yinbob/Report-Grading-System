"""
公共工具函数
"""
import os
from typing import Optional


def normalize_upload_basename(filename: Optional[str]) -> str:
    """去掉浏览器文件夹上传带来的相对路径，仅保留文件名（最后一段）。"""
    if not filename:
        return ""
    s = str(filename).strip()
    if not s:
        return ""
    s = s.replace("\\", "/")
    base = os.path.basename(s)
    return base if base else s

"""
按文件路径加载 YAML 提示词映射，带 mtime 缓存；开发环境可热加载。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml

_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _is_dev_hot_reload() -> bool:
    return os.getenv("ENVIRONMENT", "").strip().lower() in (
        "development",
        "dev",
        "local",
    )


def _cache_key(path: Path) -> str:
    return str(path.resolve())


def _normalize_str(value: Any, key: str, path: Path) -> str:
    if value is None:
        raise KeyError(f"提示词键 {key!r} 值为 null（文件 {path}）")
    if not isinstance(value, str):
        raise TypeError(
            f"提示词 {key!r} 须为字符串，实际为 {type(value).__name__}（文件 {path}）"
        )
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    return text.rstrip("\n")


def load_yaml_mapping(path: Path) -> Dict[str, Any]:
    """
    读取 YAML 文件为 dict（缓存）。文件不存在抛 FileNotFoundError。
    """
    path = path.resolve()
    key = _cache_key(path)
    if not path.is_file():
        raise FileNotFoundError(
            f"提示词 YAML 不存在: {path}。请创建该文件或检查路径。"
        )
    mtime = path.stat().st_mtime
    cached = _CACHE.get(key)
    if cached is not None:
        old_mtime, data = cached
        if not _is_dev_hot_reload() or old_mtime == mtime:
            return data
    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if raw is None:
        raise ValueError(f"提示词 YAML 为空或仅注释: {path}")
    if not isinstance(raw, dict):
        raise ValueError(f"提示词 YAML 顶层须为映射（dict）: {path}")
    _CACHE[key] = (mtime, raw)
    return raw


def get_yaml_str(path: Path, key: str) -> str:
    """读取 path 对应 YAML 中的字符串键；缺失则 KeyError。"""
    data = load_yaml_mapping(path)
    if key not in data:
        raise KeyError(
            f"提示词 YAML 缺少键 {key!r}。文件: {path}。已有键: {list(data.keys())}"
        )
    text = _normalize_str(data[key], key, path)
    if not text.strip():
        raise ValueError(f"提示词 {key!r} 为空字符串（文件 {path}）")
    return text


def clear_yaml_cache(path: Optional[Path] = None) -> None:
    """path 为 None 时清空全部缓存。"""
    global _CACHE
    if path is None:
        _CACHE = {}
        return
    _CACHE.pop(_cache_key(path.resolve()), None)

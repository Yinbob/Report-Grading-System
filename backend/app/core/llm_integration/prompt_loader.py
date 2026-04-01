"""
章节批改提示词：从 prompts/grading.yaml 加载（委托 prompt_config.loader）。
"""
from __future__ import annotations

from pathlib import Path
from typing import FrozenSet

from app.core.prompt_config.loader import clear_yaml_cache, get_yaml_str, load_yaml_mapping

_GRADING_YAML = Path(__file__).resolve().parent / "prompts" / "grading.yaml"

REQUIRED_KEYS: FrozenSet[str] = frozenset({"grade_v1", "judge"})
ALL_KEYS: FrozenSet[str] = frozenset(
    {"grade_v1", "judge", "refine_user_template", "judge_user_template"}
)


def _ensure_grading_file() -> None:
    if not _GRADING_YAML.is_file():
        raise FileNotFoundError(
            f"LLM 提示词配置文件不存在: {_GRADING_YAML}。"
            f"请创建 prompts/grading.yaml，并包含键: {sorted(ALL_KEYS)}。"
        )


def _validate_required() -> None:
    _ensure_grading_file()
    data = load_yaml_mapping(_GRADING_YAML)
    missing = [k for k in ALL_KEYS if k not in data]
    if missing:
        raise KeyError(
            f"grading.yaml 缺少必填键: {missing}。文件: {_GRADING_YAML}。"
            f"必须包含: {sorted(ALL_KEYS)}。"
        )


_validated = False


def _lazy_validate() -> None:
    global _validated
    if not _validated:
        _validate_required()
        _validated = True


def get_prompt(name: str) -> str:
    """
    grade_v1 | judge
    """
    if name not in REQUIRED_KEYS:
        raise KeyError(
            f"未知提示词名称: {name!r}。允许: {sorted(REQUIRED_KEYS)}。"
        )
    _lazy_validate()
    return get_yaml_str(_GRADING_YAML, name)


def get_grading_flow_template(key: str) -> str:
    """refine_user_template | judge_user_template"""
    if key not in ("refine_user_template", "judge_user_template"):
        raise KeyError(
            f"未知批改流程模板键: {key!r}。允许: refine_user_template, judge_user_template。"
        )
    _lazy_validate()
    return get_yaml_str(_GRADING_YAML, key)


def clear_prompt_cache() -> None:
    """清空 grading.yaml 及相关 loader 缓存。"""
    global _validated
    _validated = False
    clear_yaml_cache(_GRADING_YAML)

"""
手动批改总分（各章节得分直接相加；权重已废弃，恒为 1）
"""
import json
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.grading import GradingRule


def _upgrade_legacy_manual_scores(existing: Dict[str, Any]) -> Dict[str, Any]:
    """
    兼容旧数据：
    - 旧版自动批改将 AI 建议写在 comment 字段；
    - 没有 ai_suggestion / teacher_comment 字段。
    升级策略：
    - 若 ai_suggestion 缺失且 comment 非空，则复制 comment -> ai_suggestion；
    - teacher_comment 缺失则补空字符串；
    - 不删除旧字段，避免历史数据读取异常。
    """
    upgraded: Dict[str, Any] = {}
    for section_type, raw in existing.items():
        if not isinstance(raw, dict):
            upgraded[section_type] = raw
            continue
        item = dict(raw)
        legacy_comment = item.get("comment")
        if (item.get("ai_suggestion") in (None, "")) and legacy_comment not in (None, ""):
            item["ai_suggestion"] = legacy_comment
        if item.get("teacher_comment") is None:
            item["teacher_comment"] = ""
        upgraded[section_type] = item
    return upgraded


def resolve_section_weight(
    db: Session,
    section_type: str,
    rule_id: Optional[int] = None,
    explicit_weight: Optional[float] = None,
) -> float:
    """兼容旧调用；权重已废弃，恒返回 1.0。"""
    return 1.0


def weighted_total_from_manual_scores(manual_scores: Dict[str, Dict[str, Any]]) -> float:
    total = 0.0
    for _, data in manual_scores.items():
        if not isinstance(data, dict):
            continue
        try:
            s = float(data.get("score", 0) or 0)
        except (TypeError, ValueError):
            s = 0.0
        total += s
    return round(total, 2)


def merge_manual_adjust_with_existing(
    db: Session,
    existing_json: Optional[str],
    scores: Dict[str, Any],
) -> Tuple[Dict[str, Any], float]:
    """
    合并教师本次提交的 scores 与已有 manual_scores_json，写入 ai_suggestion / teacher_comment / weight。
    请求中 comment / teacher_comment 视为教师评语。
    """
    existing: Dict[str, Any] = {}
    if existing_json:
        try:
            existing = json.loads(existing_json)
        except json.JSONDecodeError:
            existing = {}
    existing = _upgrade_legacy_manual_scores(existing)

    manual_scores: Dict[str, Any] = {**existing}

    for section_type, score_info in scores.items():
        if isinstance(score_info, dict):
            score = score_info.get("score", 0.0)
            max_score = score_info.get("max_score", 10.0)
            rule_id = score_info.get("rule_id")
            teacher_comment = score_info.get("teacher_comment")
            if teacher_comment is None:
                teacher_comment = score_info.get("comment", "") or ""
            explicit_weight = score_info.get("weight")
        else:
            score = float(score_info) if score_info is not None else 0.0
            max_score = 10.0
            rule_id = None
            teacher_comment = ""
            explicit_weight = None

        try:
            score = max(0.0, min(float(score), float(max_score)))
        except (TypeError, ValueError):
            score = 0.0

        prev = manual_scores.get(section_type, {}) if isinstance(manual_scores.get(section_type), dict) else {}
        ai_suggestion = prev.get("ai_suggestion")
        if ai_suggestion is None and prev.get("comment"):
            ai_suggestion = prev["comment"]

        w = resolve_section_weight(db, section_type, rule_id, explicit_weight)

        entry = {
            "score": score,
            "max_score": max_score,
            "weight": w,
            "rule_id": rule_id,
            "ai_suggestion": ai_suggestion if ai_suggestion is not None else "",
            "teacher_comment": teacher_comment,
            "comment": teacher_comment,
        }
        if prev.get("deduction") is not None:
            entry["deduction"] = prev["deduction"]
        if prev.get("reason"):
            entry["reason"] = prev["reason"]
        manual_scores[section_type] = entry

    total = weighted_total_from_manual_scores(manual_scores)
    return manual_scores, total


def build_batch_manual_scores(
    db: Session,
    scores: Dict[str, Any],
) -> Tuple[Dict[str, Any], float]:
    """批量批改结果 manual-grade 专用（无 existing 合并）。"""
    manual_scores: Dict[str, Any] = {}
    for section_type, score_info in scores.items():
        if isinstance(score_info, dict):
            score = score_info.get("score", 0.0)
            comment = score_info.get("comment", "") or ""
            max_score = score_info.get("max_score", 10.0)
            rule_id = score_info.get("rule_id")
            explicit_weight = score_info.get("weight")
            teacher_comment = score_info.get("teacher_comment")
            if teacher_comment is None:
                teacher_comment = comment
        else:
            score = float(score_info) if score_info is not None else 0.0
            comment = ""
            max_score = 10.0
            rule_id = None
            explicit_weight = None
            teacher_comment = comment

        try:
            score = max(0.0, min(float(score), float(max_score)))
        except (TypeError, ValueError):
            score = 0.0

        w = resolve_section_weight(db, section_type, rule_id, explicit_weight)
        manual_scores[section_type] = {
            "score": score,
            "max_score": max_score,
            "weight": w,
            "comment": teacher_comment,
            "teacher_comment": teacher_comment,
            "rule_id": rule_id,
            "ai_suggestion": "",
        }

    total = weighted_total_from_manual_scores(manual_scores)
    return manual_scores, total

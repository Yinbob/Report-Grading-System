"""
教师手动评分与 AI 评分合并：教师分数优先，不因 AI 的 grading_failed 覆盖教师打分。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.grading import GradingRule


def resolve_max_score_for_section(
    db: Session,
    section_type: str,
    course_name: Optional[str],
) -> float:
    """按课程优先、再通用规则解析章节满分。"""
    if course_name:
        rule = (
            db.query(GradingRule)
            .filter(
                GradingRule.section_type == section_type,
                GradingRule.course_name == course_name,
                GradingRule.is_active == True,
            )
            .first()
        )
        if rule and rule.max_score is not None:
            try:
                return float(rule.max_score)
            except (TypeError, ValueError):
                pass
    rule = (
        db.query(GradingRule)
        .filter(
            GradingRule.section_type == section_type,
            GradingRule.course_name.is_(None),
            GradingRule.is_active == True,
        )
        .first()
    )
    if not rule:
        rule = (
            db.query(GradingRule)
            .filter(
                GradingRule.section_type == section_type,
                GradingRule.is_active == True,
            )
            .first()
        )
    if rule and rule.max_score is not None:
        try:
            return float(rule.max_score)
        except (TypeError, ValueError):
            pass
    return 10.0


def teacher_has_provided_score(manual_data: Any) -> bool:
    """教师在该章节是否给出了 score（含合法 0 分）。"""
    if not isinstance(manual_data, dict):
        return False
    if "score" not in manual_data:
        return False
    v = manual_data.get("score")
    if v is None:
        return False
    if isinstance(v, str) and v.strip() == "":
        return False
    return True


def merge_manual_and_ai_scores(
    db: Session,
    *,
    manual_scores: Optional[Dict[str, Any]],
    ai_analysis: Optional[Dict[str, Any]],
    course_name: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], float]:
    """
    合并教师 manual_scores 与 AI ai_analysis（含 sections）。
    - 教师对某节提供了 score 时：采用教师分数，不携带 grading_failed。
    - 否则：按 AI 的 grading_failed / score_deduction 等计算；失败节 0 分并保留 grading_failed。
    """
    ai_sections: Dict[str, Any] = {}
    if ai_analysis and isinstance(ai_analysis, dict):
        ai_sections = ai_analysis.get("sections") or {}
        if not ai_sections and isinstance(ai_analysis.get("ai_analysis"), dict):
            ai_sections = ai_analysis["ai_analysis"].get("sections") or {}

    manual_scores = manual_scores or {}
    all_types = set(ai_sections.keys()) | set(manual_scores.keys())

    final: Dict[str, Dict[str, Any]] = {}

    for section_type in all_types:
        manual_data = manual_scores.get(section_type)
        ai_data = ai_sections.get(section_type) or {}
        if not isinstance(ai_data, dict):
            ai_data = {}

        max_score = resolve_max_score_for_section(db, section_type, course_name)
        if isinstance(manual_data, dict):
            ms = manual_data.get("max_score")
            if ms is not None and ms != "":
                try:
                    max_score = float(ms)
                except (TypeError, ValueError):
                    pass
        ms_ai = ai_data.get("max_score")
        if (not manual_data or not teacher_has_provided_score(manual_data)) and ms_ai is not None and ms_ai != "":
            try:
                max_score = float(ms_ai)
            except (TypeError, ValueError):
                pass

        max_score = max(max_score, 0.0)
        if max_score <= 0:
            max_score = 10.0

        md = manual_data if isinstance(manual_data, dict) else None
        rule_id = md.get("rule_id") if md else None
        weight = 1.0

        if isinstance(manual_data, dict) and teacher_has_provided_score(manual_data):
            try:
                score = float(manual_data.get("score"))
            except (TypeError, ValueError):
                score = 0.0
            score = max(0.0, min(score, max_score))
            deduction = max_score - score
            tc = manual_data.get("teacher_comment")
            if tc is None:
                tc = manual_data.get("comment", "") or ""
            ai_reason = ai_data.get("reason", "") if ai_data else ""
            ai_sug = ai_data.get("suggestion", "") if ai_data else ""
            entry: Dict[str, Any] = {
                "score": score,
                "max_score": max_score,
                "deduction": deduction,
                "reason": tc or ai_reason,
                "suggestion": ai_sug,
                "comment": tc,
                "teacher_comment": tc,
                "weight": weight,
                "rule_id": rule_id,
            }
            if ai_data and isinstance(ai_data.get("details"), list):
                entry["details"] = ai_data.get("details", [])
            if manual_data.get("ai_suggestion") is not None:
                entry["ai_suggestion"] = manual_data.get("ai_suggestion", "")
            final[section_type] = entry
            continue

        if not ai_data:
            final[section_type] = {
                "score": 0.0,
                "max_score": max_score,
                "deduction": max_score,
                "reason": "",
                "suggestion": "",
                "weight": weight,
                "grading_failed": True,
            }
            continue

        grading_failed = bool(ai_data.get("grading_failed", False))
        if grading_failed:
            final[section_type] = {
                "score": 0.0,
                "max_score": max_score,
                "deduction": max_score,
                "reason": ai_data.get("reason", ""),
                "suggestion": ai_data.get("suggestion", ""),
                "details": ai_data.get("details", []) if isinstance(ai_data.get("details"), list) else [],
                "weight": weight,
                "grading_failed": True,
            }
        else:
            deduction = float(ai_data.get("score_deduction", 0) or 0)
            deduction = max(0.0, min(deduction, max_score))
            raw_score = ai_data.get("score")
            if raw_score is not None and raw_score != "":
                try:
                    score = float(raw_score)
                    score = max(0.0, min(score, max_score))
                    deduction = max_score - score
                except (TypeError, ValueError):
                    score = max(0.0, max_score - deduction)
            else:
                score = max(0.0, max_score - deduction)
            final[section_type] = {
                "score": score,
                "max_score": max_score,
                "deduction": deduction,
                "reason": ai_data.get("reason", ""),
                "suggestion": ai_data.get("suggestion", ""),
                "details": ai_data.get("details", []) if isinstance(ai_data.get("details"), list) else [],
                "weight": weight,
            }

    total = 0.0
    for _, info in final.items():
        if not isinstance(info, dict):
            continue
        try:
            s = float(info.get("score", 0) or 0)
        except (TypeError, ValueError):
            s = 0.0
        total += s
    total = round(total, 2)

    return final, total


def detailed_scores_teacher_override_grading_failed(
    detailed_scores: Dict[str, Any],
) -> Dict[str, Any]:
    """
    若某节同时存在 grading_failed 与显式 score（如前端已合并），以 score 为准并去掉失败标记。
    """
    if not isinstance(detailed_scores, dict):
        return detailed_scores
    out: Dict[str, Any] = {}
    for k, v in detailed_scores.items():
        if not isinstance(v, dict):
            out[k] = v
            continue
        item = dict(v)
        if item.get("grading_failed") and item.get("score") is not None and item.get("score") != "":
            try:
                ms = float(item.get("max_score", 10) or 10)
                sc = float(item.get("score"))
                sc = max(0.0, min(sc, ms))
                item["score"] = sc
                item["deduction"] = ms - sc
            except (TypeError, ValueError):
                pass
            item.pop("grading_failed", None)
        out[k] = item
    return out

"""
教师手动评分与 AI 评分合并：教师分数优先，不因 AI 的 grading_failed 覆盖教师打分。
AI 批改失败（grading_failed）时与 AutoGrader 一致：该节按满分计分，保留 grading_failed 供前端提示复核。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from app.models.grading import GradingRule
from app.config import settings


def _apply_score_calibration(score: float, max_score: float) -> float:
    """应用评分校准：缩放因子 + 最小扣分率
    
    Args:
        score: 原始得分
        max_score: 满分
    
    Returns:
        校准后的得分
    """
    if not settings.GRADING_CALIBRATION_ENABLED:
        return score
    
    # 1. 应用缩放因子
    scaled_score = score * settings.GRADING_SCORE_SCALING_FACTOR
    
    # 2. 应用最小扣分率
    if settings.GRADING_MIN_DEDUCTION_RATE > 0:
        min_deduction = max_score * settings.GRADING_MIN_DEDUCTION_RATE
        max_allowed_score = max_score - min_deduction
        scaled_score = min(scaled_score, max_allowed_score)
    
    # 3. 应用最高分上限
    if scaled_score > settings.GRADING_MAX_SCORE_CAP:
        scaled_score = settings.GRADING_MAX_SCORE_CAP
    
    return max(0.0, round(scaled_score, 2))


def clamp_ai_deduction(value: Any, max_score: float) -> float:
    """将模型给出的扣分限制在 [0, max_score]。"""
    try:
        d = float(value or 0)
    except (TypeError, ValueError):
        d = 0.0
    return max(0.0, min(d, float(max_score)))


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


def _priority_for_section_type(db: Session, section_type: str, course_name: Optional[str]) -> int:
    """与 resolve_max_score 相同的规则选取思路，取一条规则的 priority（越大越靠前）。"""
    rule = None
    if course_name:
        rule = (
            db.query(GradingRule)
            .filter(
                GradingRule.section_type == section_type,
                GradingRule.course_name == course_name,
                GradingRule.is_active == True,
            )
            .order_by(GradingRule.priority.desc())
            .first()
        )
    if not rule:
        rule = (
            db.query(GradingRule)
            .filter(
                GradingRule.section_type == section_type,
                GradingRule.course_name.is_(None),
                GradingRule.is_active == True,
            )
            .order_by(GradingRule.priority.desc())
            .first()
        )
    if not rule:
        rule = (
            db.query(GradingRule)
            .filter(
                GradingRule.section_type == section_type,
                GradingRule.is_active == True,
            )
            .order_by(GradingRule.priority.desc())
            .first()
        )
    if rule and rule.priority is not None:
        try:
            return int(rule.priority)
        except (TypeError, ValueError):
            pass
    return 0


def _section_order_from_ai(ai_analysis: Optional[Dict[str, Any]]) -> Optional[List[str]]:
    if not ai_analysis or not isinstance(ai_analysis, dict):
        return None
    raw = ai_analysis.get("section_document_order")
    if raw is None and isinstance(ai_analysis.get("ai_analysis"), dict):
        raw = ai_analysis["ai_analysis"].get("section_document_order")
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    out: List[str] = []
    for x in raw:
        if isinstance(x, str) and x.strip():
            out.append(x)
    return out if out else None


def _ordered_section_types(
    all_types: Set[str],
    document_order: Optional[List[str]],
    db: Session,
    course_name: Optional[str],
) -> List[str]:
    if not all_types:
        return []
    ordered: List[str] = []
    seen: Set[str] = set()
    if document_order:
        for k in document_order:
            if k in all_types and k not in seen:
                ordered.append(k)
                seen.add(k)
    remaining = sorted(
        all_types - seen,
        key=lambda k: (-_priority_for_section_type(db, k, course_name), k),
    )
    ordered.extend(remaining)
    return ordered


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
    - 否则：按 AI 的 score_deduction 等计算；若 grading_failed 则该节 **满分、deduction=0**，并保留 grading_failed。
    """
    ai_sections: Dict[str, Any] = {}
    if ai_analysis and isinstance(ai_analysis, dict):
        ai_sections = ai_analysis.get("sections") or {}
        if not ai_sections and isinstance(ai_analysis.get("ai_analysis"), dict):
            ai_sections = ai_analysis["ai_analysis"].get("sections") or {}

    manual_scores = manual_scores or {}
    all_types = set(ai_sections.keys()) | set(manual_scores.keys())

    doc_order = _section_order_from_ai(ai_analysis)
    ordered_keys = _ordered_section_types(all_types, doc_order, db, course_name)

    has_any_teacher_score = any(
        teacher_has_provided_score(manual_scores.get(st)) for st in ordered_keys
    )

    final: Dict[str, Dict[str, Any]] = {}

    for section_type in ordered_keys:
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
                "score": float(max_score),
                "max_score": max_score,
                "deduction": 0.0,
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
                    deduction = clamp_ai_deduction(deduction, max_score)
                    score = max(0.0, max_score - deduction)
            else:
                deduction = clamp_ai_deduction(deduction, max_score)
                score = max(0.0, max_score - deduction)
            
            # 应用评分校准（缩放因子 + 最小扣分率）
            score = _apply_score_calibration(score, max_score)
            deduction = max_score - score
            
            final[section_type] = {
                "score": score,
                "max_score": max_score,
                "deduction": deduction,
                "reason": ai_data.get("reason", ""),
                "suggestion": ai_data.get("suggestion", ""),
                "details": ai_data.get("details", []) if isinstance(ai_data.get("details"), list) else [],
                "weight": weight,
                "calibration_applied": settings.GRADING_CALIBRATION_ENABLED,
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
    规范化 score/deduction。AI 失败按满分计时仍保留 grading_failed；
    仅当教师有实质介入（分数未满，或 teacher_comment/comment 非空）时去掉失败标记。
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
                tc = (item.get("teacher_comment") or item.get("comment") or "").strip()
                if tc or sc < ms - 1e-6:
                    item.pop("grading_failed", None)
            except (TypeError, ValueError):
                pass
        out[k] = item
    return out

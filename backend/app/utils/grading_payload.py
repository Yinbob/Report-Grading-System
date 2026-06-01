"""从 batch_grading_results 行还原与 metadata 中 grading_result 兼容的字典结构。"""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from app.models.grading import BatchGradingResult


def grading_result_dict_from_batch_row(row: Optional[BatchGradingResult]) -> Optional[Dict[str, Any]]:
    """将批改结果列 + ai_analysis_json 还原为 get_teacher_document_grading_result 等接口使用的结构。"""
    if row is None:
        return None
    ai: Dict[str, Any] = {}
    if row.ai_analysis_json:
        try:
            parsed = json.loads(row.ai_analysis_json)
            if isinstance(parsed, dict):
                ai = parsed
        except json.JSONDecodeError:
            pass
    detailed_scores = ai.get("detailed_scores")
    if not isinstance(detailed_scores, dict):
        detailed_scores = {}
    return {
        "total_score": float(row.total_score or 0.0),
        "detailed_scores": detailed_scores,
        "ai_analysis": ai,
        "improvement_suggestions": row.improvement_suggestions,
        "grading_wall_seconds": ai.get("grading_wall_seconds"),
        "overall_comment": row.overall_comment,
    }

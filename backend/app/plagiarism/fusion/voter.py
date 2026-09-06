from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from app.config import settings
from app.plagiarism.vector_index.models import SearchResult
from app.plagiarism.plagiarism_log import get_plagiarism_logger

logger = get_plagiarism_logger("fusion_voter")


@dataclass
class VoteResult:
    paper_id: str
    combined_score: float = 0.0
    score_model_1: float = 0.0
    score_model_2: float = 0.0
    both_detected: bool = False
    segments: List[Dict[str, Any]] = field(default_factory=list)


class DualModelVoter:
    def __init__(
        self,
        alpha: Optional[float] = None,
        strategy: Optional[str] = None,
    ):
        self.alpha = alpha or getattr(settings, "PLAGIARISM_DUAL_FUSION_ALPHA", 0.6)
        self.strategy = strategy or getattr(
            settings, "PLAGIARISM_DUAL_FUSION_STRATEGY", "candidate_merge"
        )

    def merge_candidates(
        self,
        results_1: List[SearchResult],
        results_2: List[SearchResult],
    ) -> Dict[str, VoteResult]:
        grouped_1 = self._group_by_paper(results_1)
        grouped_2 = self._group_by_paper(results_2)
        all_paper_ids = set(grouped_1.keys()) | set(grouped_2.keys())

        merged: Dict[str, VoteResult] = {}
        for pid in all_paper_ids:
            segs_1 = grouped_1.get(pid, [])
            segs_2 = grouped_2.get(pid, [])

            score_1 = max((s.score for s in segs_1), default=0.0)
            score_2 = max((s.score for s in segs_2), default=0.0)
            both_detected = bool(segs_1) and bool(segs_2)

            if self.strategy == "candidate_merge":
                if both_detected:
                    combined = self.alpha * score_1 + (1 - self.alpha) * score_2
                    combined = min(1.0, combined * 1.1)
                elif segs_1:
                    combined = score_1 * 0.95
                else:
                    combined = score_2 * 0.90
            elif self.strategy == "weighted_score":
                combined = self.alpha * score_1 + (1 - self.alpha) * score_2
            else:
                combined = max(score_1, score_2)

            all_segs = self._merge_segments(segs_1, segs_2)

            merged[pid] = VoteResult(
                paper_id=pid,
                combined_score=combined,
                score_model_1=score_1,
                score_model_2=score_2,
                both_detected=both_detected,
                segments=all_segs,
            )

        return merged

    @staticmethod
    def _group_by_paper(results: List[SearchResult]) -> Dict[str, List[SearchResult]]:
        grouped: Dict[str, List[SearchResult]] = {}
        for r in results:
            if r.paper_id not in grouped:
                grouped[r.paper_id] = []
            grouped[r.paper_id].append(r)
        return grouped

    @staticmethod
    def _merge_segments(
        segs_1: List[SearchResult],
        segs_2: List[SearchResult],
    ) -> List[Dict[str, Any]]:
        seen: Dict[tuple, Dict[str, Any]] = {}
        for s in segs_1:
            key = (s.paper_id, s.para_index)
            if key not in seen or s.score > seen[key]["score"]:
                seen[key] = {"text": s.text, "score": s.score}

        for s in segs_2:
            key = (s.paper_id, s.para_index)
            if key not in seen or s.score > seen[key]["score"]:
                seen[key] = {"text": s.text, "score": s.score}

        segments = list(seen.values())
        segments.sort(key=lambda x: x["score"], reverse=True)
        return segments

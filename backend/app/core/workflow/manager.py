"""
Grading workflow state management
"""
from sqlalchemy.orm import Session
from app.models.submission import Submission, SubmissionStatus
from app.models.grading import GradingResult, GradingHistory


class WorkflowManager:
    """Manage grading workflow states"""
    
    def __init__(self, db: Session):
        self.db = db
    
    def submit_assignment(self, submission: Submission) -> Submission:
        """Handle assignment submission"""
        submission.status = SubmissionStatus.SUBMITTED
        self.db.commit()
        self.db.refresh(submission)
        return submission
    
    def start_grading(self, submission: Submission, grader_id: int, allow_regrade: bool = True) -> GradingResult:
        """
        Start grading process
        
        Args:
            submission: Submission to grade
            grader_id: ID of the grader
            allow_regrade: If True, allow re-grading even if grading result exists (default: True)
        
        Returns:
            GradingResult object
        """
        # Create grading result if not exists
        grading_result = submission.grading_result
        
        if not grading_result:
            # Create new grading result
            grading_result = GradingResult(
                submission_id=submission.id,
                grader_id=grader_id
            )
            self.db.add(grading_result)
            self.db.commit()
            self.db.refresh(grading_result)
            
            # Record history
            history = GradingHistory(
                grading_result_id=grading_result.id,
                action="start_grading",
                comment="开始批改"
            )
            self.db.add(history)
        else:
            # If grading result exists and re-grading is allowed, reset scores and record history
            if allow_regrade:
                # Save old score before resetting
                old_score = grading_result.total_score
                
                # Reset scores (只重置动态评分相关字段，固定字段保留但不使用)
                grading_result.total_score = 0.0
                grading_result.manual_scores_json = None
                grading_result.confidence_score = None
                grading_result.ai_analysis_json = None
                grading_result.improvement_suggestions = None
                grading_result.overall_comment = None
                
                # Record history for re-grading
                history = GradingHistory(
                    grading_result_id=grading_result.id,
                    action="re_start_grading",
                    comment="重新开始批改",
                    old_score=old_score
                )
                self.db.add(history)
        
        self.db.commit()
        self.db.refresh(grading_result)
        
        return grading_result
    
    def complete_auto_grading(
        self,
        grading_result: GradingResult,
        ai_result: dict
    ) -> GradingResult:
        """Complete automatic grading - 使用动态评分系统"""
        import json
        
        # 将详细评分结果保存到 manual_scores_json（动态评分）
        detailed_scores = ai_result.get('detailed_scores', {})
        manual_scores = {}
        
        # 将 detailed_scores 转换为 manual_scores_json 格式
        for section_type, score_info in detailed_scores.items():
            if isinstance(score_info, dict):
                manual_scores[section_type] = {
                    'score': score_info.get('score', 0.0),
                    'max_score': score_info.get('max_score', 10.0),
                    'comment': score_info.get('suggestion', ''),
                    'deduction': score_info.get('deduction', 0.0),
                    'reason': score_info.get('reason', '')
                }
        
        # 保存动态评分结果
        grading_result.manual_scores_json = json.dumps(manual_scores, ensure_ascii=False)
        grading_result.total_score = ai_result.get('total_score', 0)
        grading_result.improvement_suggestions = ai_result.get('improvement_suggestions', '')
        grading_result.confidence_score = ai_result.get('confidence_score', 0.5)
        grading_result.ai_analysis_json = json.dumps(ai_result.get('ai_analysis', {}), ensure_ascii=False)
        
        # Record history
        history = GradingHistory(
            grading_result_id=grading_result.id,
            action="auto_grade",
            new_score=grading_result.total_score,
            comment="AI自动批改完成"
        )
        self.db.add(history)
        
        self.db.commit()
        self.db.refresh(grading_result)
        
        return grading_result
    
    def manual_adjust(
        self,
        grading_result: GradingResult,
        scores: dict,
        overall_comment: str
    ) -> GradingResult:
        """
        Manual adjustment of grading results - supports dynamic rules
        
        Args:
            grading_result: GradingResult object
            scores: Dict with format {"section_type": {"score": float, "comment": str, "max_score": float, "rule_id": int}, ...}
            overall_comment: Overall comment string
        """
        import json
        from app.models.grading import GradingRule
        
        old_score = grading_result.total_score
        
        # 构建动态评分结果
        manual_scores = {}
        total_score = 0.0
        
        # 处理动态评分项（基于规则）
        for section_type, score_info in scores.items():
            if isinstance(score_info, dict):
                score = score_info.get('score', 0.0)
                comment = score_info.get('comment', '')
                max_score = score_info.get('max_score', 10.0)
                rule_id = score_info.get('rule_id')
            else:
                # 兼容旧格式：直接是分数
                score = float(score_info) if score_info is not None else 0.0
                comment = ''
                max_score = 10.0
                rule_id = None
            
            # 验证分数范围
            score = max(0.0, min(float(score), float(max_score)))
            
            manual_scores[section_type] = {
                'score': score,
                'max_score': max_score,
                'comment': comment,
                'rule_id': rule_id
            }
            
            # 累加总分（简单相加，不考虑权重）
            total_score += score
        
        # 保存动态评分结果到JSON（不再更新固定字段）
        grading_result.manual_scores_json = json.dumps(manual_scores, ensure_ascii=False)
        grading_result.total_score = total_score
        grading_result.overall_comment = overall_comment
        
        # Record history
        history = GradingHistory(
            grading_result_id=grading_result.id,
            action="manual_adjust",
            old_score=old_score,
            new_score=grading_result.total_score,
            comment=overall_comment
        )
        self.db.add(history)
        
        self.db.commit()
        self.db.refresh(grading_result)
        
        return grading_result
    

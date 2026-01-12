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
                
                # Reset scores to 0 (will be updated by auto-grading)
                grading_result.total_score = 0.0
                grading_result.score_terminology = 0.0
                grading_result.score_history = 0.0
                grading_result.score_theory = 0.0
                grading_result.score_application = 0.0
                grading_result.score_trends = 0.0
                grading_result.score_references = 0.0
                grading_result.score_structure = 0.0
                grading_result.score_language = 0.0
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
        """Complete automatic grading"""
        # Update scores
        detailed_scores = ai_result.get('detailed_scores', {})
        
        grading_result.score_terminology = detailed_scores.get('terminology', {}).get('score', 0)
        grading_result.score_history = detailed_scores.get('history', {}).get('score', 0)
        grading_result.score_theory = detailed_scores.get('theory', {}).get('score', 0)
        grading_result.score_application = detailed_scores.get('application', {}).get('score', 0)
        grading_result.score_trends = detailed_scores.get('trends', {}).get('score', 0)
        grading_result.score_references = detailed_scores.get('references', {}).get('score', 0)
        grading_result.score_structure = detailed_scores.get('structure', {}).get('score', 0)
        grading_result.score_language = detailed_scores.get('language', {}).get('score', 0)
        
        grading_result.total_score = ai_result.get('total_score', 0)
        grading_result.improvement_suggestions = ai_result.get('improvement_suggestions', '')
        grading_result.confidence_score = ai_result.get('confidence_score', 0.5)
        
        import json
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
        
        # 保存动态评分结果到JSON
        grading_result.manual_scores_json = json.dumps(manual_scores, ensure_ascii=False)
        grading_result.total_score = total_score
        grading_result.overall_comment = overall_comment
        
        # 为了向后兼容，也更新旧的固定字段（如果scores中包含这些字段）
        # 这允许旧的前端代码继续工作
        legacy_mapping = {
            'terminology': 'score_terminology',
            'history': 'score_history',
            'theory': 'score_theory',
            'application': 'score_application',
            'trends': 'score_trends',
            'references': 'score_references',
            'structure': 'score_structure',
            'language': 'score_language'
        }
        
        for legacy_key, model_field in legacy_mapping.items():
            if legacy_key in scores:
                score_info = scores[legacy_key]
                if isinstance(score_info, dict):
                    score = score_info.get('score', 0.0)
                else:
                    score = float(score_info) if score_info is not None else 0.0
                setattr(grading_result, model_field, score)
        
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
    
    def publish_result(self, grading_result: GradingResult) -> GradingResult:
        """Publish grading result to student"""
        from datetime import datetime
        
        grading_result.is_published = True
        grading_result.published_at = datetime.utcnow()
        
        # Update submission status
        submission = grading_result.submission
        submission.status = SubmissionStatus.GRADED
        
        # Record history
        history = GradingHistory(
            grading_result_id=grading_result.id,
            action="publish",
            new_score=grading_result.total_score,
            comment="批改结果已发布"
        )
        self.db.add(history)
        
        self.db.commit()
        self.db.refresh(grading_result)
        
        return grading_result
    
    def request_revision(self, submission: Submission) -> Submission:
        """Request student to revise"""
        submission.status = SubmissionStatus.NEED_REVISION
        self.db.commit()
        self.db.refresh(submission)
        return submission


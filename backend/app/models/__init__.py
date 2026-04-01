"""
Database models
"""
from app.models.user import User
from app.models.assignment import Assignment
from app.models.submission import Submission, SubmissionVersion
from app.models.grading import GradingResult, GradingRule, GradingHistory, BatchGradingResult
from app.models.llm_config import UserLLMConfig
from app.models.audit_log import AuditLog, LogAction
from app.models.batch_task import BatchGradingTask, BatchTaskStatus
from app.models.history_document import HistoryDocument
from app.models.teacher_document import TeacherDocument
from app.models.plagiarism_task import PlagiarismCheckTask, PlagiarismTaskStatus

__all__ = [
    "User",
    "Assignment",
    "Submission",
    "SubmissionVersion",
    "GradingResult",
    "GradingRule",
    "GradingHistory",
    "BatchGradingResult",
    "UserLLMConfig",
    "AuditLog",
    "LogAction",
    "BatchGradingTask",
    "BatchTaskStatus",
    "HistoryDocument",
    "TeacherDocument",
    "PlagiarismCheckTask",
    "PlagiarismTaskStatus",
]


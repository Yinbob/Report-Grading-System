"""
Database models
"""
from app.models.user import User
# 已删除 Class, ClassStudent, ClassTeacher
from app.models.assignment import Assignment
# 已删除 AssignmentClass
from app.models.submission import Submission, SubmissionVersion
from app.models.grading import GradingResult, GradingRule, GradingHistory, BatchGradingResult
from app.models.llm_config import UserLLMConfig
from app.models.comment_library import CommentLibrary
from app.models.audit_log import AuditLog, LogAction
from app.models.batch_task import BatchGradingTask, BatchTaskStatus
from app.models.history_document import HistoryDocument
from app.models.teacher_document import TeacherDocument

__all__ = [
    "User",
    # 已删除 Class, ClassStudent, ClassTeacher
    "Assignment",
    # 已删除 AssignmentClass
    "Submission",
    "SubmissionVersion",
    "GradingResult",
    "GradingRule",
    "GradingHistory",
    "BatchGradingResult",
    "UserLLMConfig",
    "CommentLibrary",
    "AuditLog",
    "LogAction",
    "BatchGradingTask",
    "BatchTaskStatus",
    "HistoryDocument",
    "TeacherDocument",
]


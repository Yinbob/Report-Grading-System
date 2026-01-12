"""
Pydantic schemas for API requests and responses
"""
from app.schemas.auth import Token, LoginRequest
from app.schemas.user import UserCreate, UserResponse, UserUpdate
# 已删除 class_schema 相关导入
from app.schemas.assignment import AssignmentCreate, AssignmentResponse, AssignmentUpdate
from app.schemas.submission import SubmissionResponse, SubmissionCreate
from app.schemas.grading import GradingResultResponse, GradingRuleCreate, GradingRuleResponse

__all__ = [
    "Token",
    "LoginRequest",
    "UserCreate",
    "UserResponse",
    "UserUpdate",
    # 已删除 ClassCreate, ClassResponse, ClassUpdate
    "AssignmentCreate",
    "AssignmentResponse",
    "AssignmentUpdate",
    "SubmissionResponse",
    "SubmissionCreate",
    "GradingResultResponse",
    "GradingRuleCreate",
    "GradingRuleResponse",
]


"""
Pydantic schemas for API requests and responses
"""
from app.schemas.grading import GradingRuleCreate, GradingRuleResponse

__all__ = [
    "GradingRuleCreate",
    "GradingRuleResponse",
]

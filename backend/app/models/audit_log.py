"""
Audit log model
"""
from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Enum
from sqlalchemy.orm import relationship
import enum
from app.database import Base, utc_now


class LogAction(str, enum.Enum):
    """Log action enumeration"""
    LOGIN = "login"
    LOGOUT = "logout"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    VIEW = "view"
    EXPORT = "export"
    IMPORT = "import"
    GRADE = "grade"
    PUBLISH = "publish"
    SUBMIT = "submit"
    ERROR = "error"


class AuditLog(Base):
    """Audit log model"""
    __tablename__ = "audit_logs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    action = Column(Enum(LogAction), nullable=False, index=True)
    resource_type = Column(String(64), nullable=False)  # e.g., "assignment", "submission", "grading"
    resource_id = Column(Integer, nullable=True)
    description = Column(Text)
    ip_address = Column(String(45))
    user_agent = Column(String(512))
    error_message = Column(Text)  # For error logs
    created_at = Column(DateTime(timezone=True), default=utc_now, index=True)
    
    # Relationships
    user = relationship("User", backref="audit_logs")


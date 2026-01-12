"""
Audit logging utility
"""
from typing import Optional
from sqlalchemy.orm import Session
from app.models.audit_log import AuditLog, LogAction
from fastapi import Request


def log_action(
    db: Session,
    action: LogAction,
    resource_type: str,
    user_id: Optional[int] = None,
    resource_id: Optional[int] = None,
    description: Optional[str] = None,
    request: Optional[Request] = None,
    error_message: Optional[str] = None
):
    """Log an action to audit log"""
    ip_address = None
    user_agent = None
    
    if request:
        ip_address = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent")
    
    log_entry = AuditLog(
        user_id=user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        description=description,
        ip_address=ip_address,
        user_agent=user_agent,
        error_message=error_message
    )
    
    db.add(log_entry)
    db.commit()
    return log_entry


"""
Audit logs API routes
"""
from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from app.database import get_db
from app.models.audit_log import AuditLog, LogAction
from pydantic import BaseModel
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/audit-logs", tags=["audit-logs"])
logger = get_logger("audit_logs")


class AuditLogResponse(BaseModel):
    """Audit log response schema"""
    id: int
    user_id: Optional[int]
    action: str
    resource_type: str
    resource_id: Optional[int]
    description: Optional[str]
    ip_address: Optional[str]
    error_message: Optional[str]
    created_at: str
    
    class Config:
        from_attributes = True


@router.get("", response_model=List[AuditLogResponse])
async def get_audit_logs(
    action: Optional[str] = None,
    resource_type: Optional[str] = None,
    user_id: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """Get audit logs (teacher only)"""
    query = db.query(AuditLog)
    
    if action:
        try:
            action_enum = LogAction(action)
            query = query.filter(AuditLog.action == action_enum)
        except ValueError:
            pass
    
    if resource_type:
        query = query.filter(AuditLog.resource_type == resource_type)
    
    if user_id:
        query = query.filter(AuditLog.user_id == user_id)
    
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date.replace('Z', '+00:00'))
            query = query.filter(AuditLog.created_at >= start_dt)
        except ValueError:
            logger.warning("忽略无效的 start_date 查询参数: %r", start_date)
    
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date.replace('Z', '+00:00'))
            query = query.filter(AuditLog.created_at <= end_dt)
        except ValueError:
            logger.warning("忽略无效的 end_date 查询参数: %r", end_date)
    
    # Get total count
    total = query.count()
    
    # Pagination
    offset = (page - 1) * page_size
    logs = query.order_by(AuditLog.created_at.desc()).offset(offset).limit(page_size).all()
    
    result = []
    for log in logs:
        result.append({
            "id": log.id,
            "user_id": log.user_id,
            "action": log.action.value if hasattr(log.action, 'value') else str(log.action),
            "resource_type": log.resource_type,
            "resource_id": log.resource_id,
            "description": log.description,
            "ip_address": log.ip_address,
            "error_message": log.error_message,
            "created_at": log.created_at.isoformat() if log.created_at else None
        })
    
    return result


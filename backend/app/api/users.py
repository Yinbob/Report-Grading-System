"""
User management API routes
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.database import get_db
from app.core.auth.security import get_current_active_user
from app.models.user import User
from app.schemas.user import UserResponse, UserUpdate
from app.utils.logger import get_logger

router = APIRouter(prefix="/api/users", tags=["users"])
logger = get_logger("users")


@router.get("/profile", response_model=UserResponse)
async def get_profile(
    current_user: User = Depends(get_current_active_user)
):
    """Get current user profile"""
    logger.debug(
        f"获取用户信息 - ID: {current_user.id}, 用户名: {current_user.username}, "
        f"角色: {current_user.role.value if hasattr(current_user.role, 'value') else current_user.role}"
    )
    return current_user


@router.put("/profile", response_model=UserResponse)
async def update_profile(
    user_update: UserUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db)
):
    """Update current user profile"""
    if user_update.name:
        current_user.name = user_update.name
    if user_update.email:
        current_user.email = user_update.email
    if user_update.password:
        from app.core.auth.security import get_password_hash
        current_user.password_hash = get_password_hash(user_update.password)
    
    db.commit()
    db.refresh(current_user)
    return current_user


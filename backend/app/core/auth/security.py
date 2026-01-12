"""
Security utilities for authentication and authorization
"""
from datetime import datetime, timedelta
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.models.user import User, UserRole
from app.utils.logger import get_logger

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/login")
logger = get_logger("security")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against a hash"""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Hash a password"""
    return pwd_context.hash(password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """Create a JWT access token"""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "type": "access"})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def create_refresh_token(data: dict) -> str:
    """Create a JWT refresh token"""
    to_encode = data.copy()
    # Refresh token expires in 7 days
    expire = datetime.utcnow() + timedelta(days=7)
    to_encode.update({"exp": expire, "type": "refresh"})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def verify_token(token: str) -> Optional[dict]:
    """Verify and decode a JWT token"""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        return payload
    except JWTError:
        return None


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> User:
    """Get current authenticated user"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = verify_token(token)
    if payload is None:
        raise credentials_exception
    username: str = payload.get("sub")
    if username is None:
        raise credentials_exception
    user = db.query(User).filter(User.username == username).first()
    if user is None:
        raise credentials_exception
    return user


async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """Get current active user"""
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


def require_role(allowed_roles: list[UserRole]):
    """Dependency factory for role-based access control"""
    async def role_checker(current_user: User = Depends(get_current_active_user)) -> User:
        # 确保角色比较正确：支持枚举和字符串比较
        user_role = current_user.role
        
        # 统一转换为字符串进行比较（最可靠的方式）
        # 获取用户角色的字符串值
        if isinstance(user_role, UserRole):
            user_role_str = user_role.value
        elif hasattr(user_role, 'value'):
            user_role_str = user_role.value
        else:
            # 可能是字符串或其他类型
            user_role_str = str(user_role).lower()
        
        # 获取允许角色的字符串值列表
        allowed_role_strs = []
        for r in allowed_roles:
            if isinstance(r, UserRole):
                allowed_role_strs.append(r.value)
            elif hasattr(r, 'value'):
                allowed_role_strs.append(r.value)
            else:
                allowed_role_strs.append(str(r).lower())
        
        logger.debug(
            f"权限检查 - 用户: {current_user.username} (ID: {current_user.id}), "
            f"角色: {user_role_str}, 允许的角色: {allowed_role_strs}"
        )
        
        # 进行字符串比较（不区分大小写）
        if user_role_str.lower() not in [r.lower() for r in allowed_role_strs]:
            logger.warning(
                f"权限检查失败 - 用户 '{current_user.username}' (角色: {user_role_str}) "
                f"不在允许的角色列表中: {allowed_role_strs}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Not enough permissions. Your role is '{user_role_str}', but required roles are: {allowed_role_strs}"
            )
        
        logger.debug(f"权限检查通过 - 用户 '{current_user.username}' (角色: {user_role_str})")
        return current_user
    return role_checker


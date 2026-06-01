"""
单教师部署下，user_llm_configs 行归属的 users.id 解析。

与界面「LLM 配置」一致：优先 id=1，否则 username=teacher，再否则首条用户；
必要时创建占位教师（仅 flush，由请求结束时 get_db 提交）。
"""
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.user import User, UserRole
from app.utils.password import get_password_hash


def llm_config_owner_user_id(db: Session) -> int:
    u = db.query(User).filter(User.id == 1).first()
    if u:
        return 1
    u = db.query(User).filter(User.username == "teacher").first()
    if u:
        return u.id
    u = db.query(User).order_by(User.id.asc()).first()
    if u:
        return u.id
    teacher = User(
        username="teacher",
        password_hash=get_password_hash("teacher123"),
        name="默认教师",
        email="teacher@example.com",
        role=UserRole.TEACHER,
    )
    db.add(teacher)
    try:
        db.flush()
        return teacher.id
    except IntegrityError:
        db.rollback()
        u = db.query(User).filter(User.username == "teacher").first()
        if u:
            return u.id
        u = db.query(User).order_by(User.id.asc()).first()
        if u:
            return u.id
        raise

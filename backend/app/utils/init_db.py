"""
Initialize database with sample data
"""
import sys
from pathlib import Path

# Add backend directory to Python path
backend_dir = Path(__file__).parent.parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from sqlalchemy.orm import Session
from app.database import SessionLocal, engine, Base
from app.models.user import User, UserRole
# 已删除 Class, ClassStudent, ClassTeacher 导入
from app.core.auth.security import get_password_hash
from app.utils.logger import get_logger

logger = get_logger("init_db")


def init_db():
    """Initialize database with sample data"""
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    
    try:
        # Create teacher user
        teacher = db.query(User).filter(User.username == "teacher").first()
        if not teacher:
            teacher = User(
                username="teacher",
                password_hash=get_password_hash("teacher123"),
                name="张老师",
                email="teacher@example.com",
                role=UserRole.TEACHER
            )
            db.add(teacher)
        
        # Create student user
        student = db.query(User).filter(User.username == "student").first()
        if not student:
            student = User(
                username="student",
                password_hash=get_password_hash("student123"),
                name="学生",
                student_id="2021001",
                email="student@example.com",
                role=UserRole.STUDENT
            )
            db.add(student)
        
        db.commit()
        
        # 已删除班级初始化代码
        
        logger.info("数据库初始化成功！")
        logger.info("示例用户:")
        logger.info("  教师: username=teacher, password=teacher123")
        logger.info("  学生: username=student, password=student123")
        
    except Exception as e:
        logger.error(f"数据库初始化失败: {e}", exc_info=True)
        db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    init_db()


"""
清理数据库脚本：删除所有数据，但保留老师和学生账号
"""
import sys
from pathlib import Path

# Add backend directory to Python path
backend_dir = Path(__file__).parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from sqlalchemy.orm import Session
from app.database import SessionLocal
from app.models import (
    Class, ClassStudent, ClassTeacher,
    Assignment, AssignmentClass,
    Submission, SubmissionVersion,
    GradingResult, GradingRule, GradingHistory,
    UserLLMConfig,
    CommentLibrary,
    AuditLog,
    BatchGradingTask,
    HistoryDocument,
    User, UserRole
)


def clear_database():
    """清理数据库，保留老师和学生账号"""
    db = SessionLocal()
    
    try:
        print("开始清理数据库...")
        
        # 获取要保留的用户ID
        teacher = db.query(User).filter(User.username == "teacher").first()
        student = db.query(User).filter(User.username == "student").first()
        
        teacher_id = teacher.id if teacher else None
        student_id = student.id if student else None
        
        print(f"保留用户账号: teacher (ID: {teacher_id}), student (ID: {student_id})")
        
        # 删除历史文档
        deleted = db.query(HistoryDocument).delete()
        print(f"删除历史文档: {deleted} 条")
        
        # 删除批量任务
        deleted = db.query(BatchGradingTask).delete()
        print(f"删除批量任务: {deleted} 条")
        
        # 删除审计日志
        deleted = db.query(AuditLog).delete()
        print(f"删除审计日志: {deleted} 条")
        
        # 删除评论库
        deleted = db.query(CommentLibrary).delete()
        print(f"删除评论库: {deleted} 条")
        
        # 删除LLM配置
        deleted = db.query(UserLLMConfig).delete()
        print(f"删除LLM配置: {deleted} 条")
        
        # 删除批改历史
        deleted = db.query(GradingHistory).delete()
        print(f"删除批改历史: {deleted} 条")
        
        # 删除批改结果
        deleted = db.query(GradingResult).delete()
        print(f"删除批改结果: {deleted} 条")
        
        # 删除评分规则
        deleted = db.query(GradingRule).delete()
        print(f"删除评分规则: {deleted} 条")
        
        # 删除提交版本
        deleted = db.query(SubmissionVersion).delete()
        print(f"删除提交版本: {deleted} 条")
        
        # 删除提交
        deleted = db.query(Submission).delete()
        print(f"删除提交: {deleted} 条")
        
        # 删除作业-班级关联
        deleted = db.query(AssignmentClass).delete()
        print(f"删除作业-班级关联: {deleted} 条")
        
        # 删除作业
        deleted = db.query(Assignment).delete()
        print(f"删除作业: {deleted} 条")
        
        # 删除班级-学生关联
        deleted = db.query(ClassStudent).delete()
        print(f"删除班级-学生关联: {deleted} 条")
        
        # 删除班级-教师关联
        deleted = db.query(ClassTeacher).delete()
        print(f"删除班级-教师关联: {deleted} 条")
        
        # 删除班级
        deleted = db.query(Class).delete()
        print(f"删除班级: {deleted} 条")
        
        # 删除其他用户（保留teacher和student）
        if teacher_id and student_id:
            deleted = db.query(User).filter(
                User.id.notin_([teacher_id, student_id])
            ).delete()
            print(f"删除其他用户: {deleted} 条")
        elif teacher_id:
            deleted = db.query(User).filter(User.id != teacher_id).delete()
            print(f"删除其他用户: {deleted} 条")
        elif student_id:
            deleted = db.query(User).filter(User.id != student_id).delete()
            print(f"删除其他用户: {deleted} 条")
        else:
            print("警告: 未找到teacher或student账号，将保留所有用户")
        
        db.commit()
        print("\n数据库清理完成！")
        print("保留的账号:")
        if teacher:
            print(f"  - 教师: {teacher.username} (ID: {teacher.id})")
        if student:
            print(f"  - 学生: {student.username} (ID: {student.id})")
        
    except Exception as e:
        print(f"清理数据库时出错: {e}")
        import traceback
        traceback.print_exc()
        db.rollback()
    finally:
        db.close()


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='清理数据库，保留老师和学生账号')
    parser.add_argument('--yes', '-y', action='store_true', help='自动确认，跳过交互式提示')
    args = parser.parse_args()
    
    print("=" * 60)
    print("数据库清理脚本")
    print("=" * 60)
    print("\n此脚本将执行以下操作：")
    print("1. 删除所有班级、作业、提交、批改等数据")
    print("2. 删除所有历史文档、审计日志等")
    print("3. 删除除teacher和student之外的所有用户")
    print("4. 保留teacher和student账号")
    print("\n注意：此操作不可逆！")
    print("=" * 60)
    
    if not args.yes:
        try:
            response = input("\n是否继续执行清理？(y/n): ")
            if response.lower() != 'y':
                print("清理已取消")
                sys.exit(0)
        except EOFError:
            print("\n非交互式环境，自动继续执行清理...")
    
    clear_database()


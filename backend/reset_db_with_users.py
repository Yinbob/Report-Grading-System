"""
重置数据库，但保留用户账号密码
"""
import sys
import os
import sqlite3
from pathlib import Path
from shutil import copy2

# Add backend directory to Python path
backend_dir = Path(__file__).parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.database import engine, SessionLocal, Base
from app.models.user import User, UserRole
from app.models.llm_config import UserLLMConfig
from app.core.auth.security import get_password_hash
from app.utils.logger import get_logger
from app.config import settings

logger = get_logger("reset_db")

def backup_and_reset_db():
    """备份用户数据，删除数据库，重新创建并恢复用户"""
    
    db_path = Path("course_grading.db")
    backup_path = Path("course_grading.db.backup")
    
    # 步骤1: 备份现有数据库（如果存在）
    if db_path.exists():
        logger.info("备份现有数据库...")
        copy2(str(db_path), str(backup_path))
        logger.info(f"数据库已备份到: {backup_path}")
        
        # 读取现有用户数据
        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        
        users_data = []
        llm_configs_data = []
        
        try:
            # 检查并读取用户数据
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
            if cursor.fetchone():
                cursor.execute("SELECT id, username, password_hash, name, email, student_id, role, is_active FROM users")
                users_data = cursor.fetchall()
                logger.info(f"找到 {len(users_data)} 个用户，将保留这些账号")
                
                # 读取大模型配置数据（如果有用户）
                if users_data:
                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='user_llm_configs'")
                    if cursor.fetchone():
                        # 读取所有配置，稍后根据 user_id 匹配
                        cursor.execute("""
                            SELECT user_id, config_name, api_key, api_base, model, timeout, max_retries, 
                                   provider_name, is_active, last_tested_at, last_test_result
                            FROM user_llm_configs
                        """)
                        llm_configs_data = cursor.fetchall()
                        logger.info(f"找到 {len(llm_configs_data)} 个大模型配置，将保留这些配置")
            else:
                logger.info("users 表不存在，将创建新的示例账号")
        except Exception as e:
            logger.warning(f"读取数据失败: {e}，将创建新的示例账号")
            users_data = []
            llm_configs_data = []
        finally:
            conn.close()
    else:
        users_data = []
        logger.info("数据库文件不存在，将创建新数据库")
    
    # 步骤2: 删除现有数据库文件
    if db_path.exists():
        logger.info("删除现有数据库文件...")
        # 确保所有连接都已关闭
        engine.dispose()
        os.remove(str(db_path))
        logger.info("数据库文件已删除")
    
    # 步骤3: 重新创建数据库表
    logger.info("重新创建数据库表...")
    Base.metadata.create_all(bind=engine)
    logger.info("数据库表已创建")
    
    # 步骤4: 恢复或创建用户账号和大模型配置
    db = SessionLocal()
    try:
        # 创建用户ID映射表（旧ID -> 新ID）
        user_id_map = {}
        
        if users_data:
            logger.info("恢复用户账号...")
            for user_row in users_data:
                old_user_id, username, password_hash, name, email, student_id, role, is_active = user_row
                try:
                    # 处理角色映射：ADMIN -> TEACHER
                    # UserRole 枚举的值是小写的 "student" 和 "teacher"
                    if role:
                        role_lower = role.lower() if isinstance(role, str) else str(role).lower()
                        if role_lower == "admin":
                            user_role = UserRole.TEACHER
                        elif role_lower == "teacher":
                            user_role = UserRole.TEACHER
                        elif role_lower == "student":
                            user_role = UserRole.STUDENT
                        else:
                            # 未知角色，默认为学生
                            logger.warning(f"未知角色 '{role}'，设置为 STUDENT")
                            user_role = UserRole.STUDENT
                    else:
                        user_role = UserRole.STUDENT
                    
                    user = User(
                        username=username,
                        password_hash=password_hash,
                        name=name if name else username,
                        email=email,
                        student_id=student_id,
                        role=user_role,
                        is_active=bool(is_active) if is_active is not None else True
                    )
                    db.add(user)
                    db.flush()  # 获取新ID
                    user_id_map[old_user_id] = user.id
                except Exception as e:
                    logger.warning(f"恢复用户 {username} 失败: {e}，跳过")
                    continue
            
            db.commit()
            logger.info(f"已恢复用户账号（共处理 {len(users_data)} 个）")
            
            # 恢复大模型配置
            if llm_configs_data and user_id_map:
                logger.info("恢复大模型配置...")
                restored_count = 0
                for config_row in llm_configs_data:
                    old_user_id, config_name, api_key, api_base, model, timeout, max_retries, \
                    provider_name, is_active, last_tested_at, last_test_result = config_row
                    
                    # 查找对应的新用户ID
                    new_user_id = user_id_map.get(old_user_id)
                    if not new_user_id:
                        logger.warning(f"配置的用户ID {old_user_id} 不存在，跳过该配置")
                        continue
                    
                    try:
                        config = UserLLMConfig(
                            user_id=new_user_id,
                            config_name=config_name or "默认配置",
                            api_key=api_key,
                            api_base=api_base or "https://api.deepseek.com",
                            model=model or "deepseek-chat",
                            timeout=timeout or 60,
                            max_retries=max_retries or 3,
                            provider_name=provider_name or "DeepSeek",
                            is_active=bool(is_active) if is_active is not None else True,
                            last_tested_at=last_tested_at,
                            last_test_result=last_test_result
                        )
                        db.add(config)
                        restored_count += 1
                    except Exception as e:
                        logger.warning(f"恢复配置失败: {e}，跳过")
                        continue
                
                db.commit()
                logger.info(f"已恢复大模型配置（共 {restored_count} 个）")
        else:
            # 创建默认示例账号
            logger.info("创建默认示例账号...")
            
            teacher = User(
                username="teacher",
                password_hash=get_password_hash("teacher123"),
                name="张老师",
                email="teacher@example.com",
                role=UserRole.TEACHER
            )
            db.add(teacher)
            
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
            logger.info("已创建默认示例账号:")
            logger.info("  教师: username=teacher, password=teacher123")
            logger.info("  学生: username=student, password=student123")
            
    except Exception as e:
        logger.error(f"恢复用户账号失败: {e}", exc_info=True)
        db.rollback()
    finally:
        db.close()
    
    logger.info("数据库重置完成！")
    logger.info(f"备份文件保存在: {backup_path}")


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="重置数据库，但保留用户账号密码")
    parser.add_argument("--yes", action="store_true", help="跳过确认，直接执行")
    args = parser.parse_args()
    
    print("=" * 60)
    print("数据库重置：清空数据但保留用户账号密码")
    print("=" * 60)
    print()
    
    if not args.yes:
        print("警告：此操作将删除除用户账号外的所有数据！")
        try:
            response = input("确认继续？(yes/no): ")
            if response.lower() != "yes":
                print("操作已取消")
                sys.exit(0)
        except EOFError:
            print("非交互式环境，使用 --yes 参数跳过确认")
            sys.exit(1)
    
    try:
        backup_and_reset_db()
        print("\n数据库重置成功！")
    except Exception as e:
        print(f"\n数据库重置失败: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


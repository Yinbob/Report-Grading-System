"""
删除班级相关的数据库表
"""
import sqlite3
import os
from pathlib import Path

def remove_class_tables():
    """删除班级相关的表"""
    db_path = Path(__file__).parent / "course_grading.db"
    
    if not db_path.exists():
        print(f"数据库文件不存在: {db_path}")
        return
    
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    
    try:
        # 删除外键约束检查（SQLite 需要）
        cursor.execute("PRAGMA foreign_keys = OFF")
        
        # 删除表的顺序（先删除依赖表）
        tables_to_drop = [
            "assignment_classes",  # 作业-班级关联表
            "class_students",      # 班级-学生关联表
            "class_teachers",      # 班级-教师关联表
            "classes"              # 班级表
        ]
        
        for table in tables_to_drop:
            try:
                cursor.execute(f"DROP TABLE IF EXISTS {table}")
                print(f"[OK] 已删除表: {table}")
            except Exception as e:
                print(f"[WARN] 删除表 {table} 时出错: {e}")
        
        # 重新启用外键约束
        cursor.execute("PRAGMA foreign_keys = ON")
        
        conn.commit()
        print("[OK] 所有班级相关表已删除")
        
    except Exception as e:
        conn.rollback()
        print(f"[ERROR] 删除表失败: {e}")
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    import sys
    # 支持命令行参数跳过确认
    if len(sys.argv) > 1 and sys.argv[1] == '--yes':
        remove_class_tables()
    else:
        print("警告：此操作将永久删除所有班级相关的数据！")
        try:
            response = input("确认继续？(yes/no): ")
            if response.lower() == 'yes':
                remove_class_tables()
            else:
                print("操作已取消")
        except EOFError:
            # 非交互式环境，直接执行
            remove_class_tables()


"""
添加 manual_scores_json 列到 grading_results 表
"""
import sqlite3
import os
from pathlib import Path

def migrate_database():
    """添加 manual_scores_json 列"""
    # 尝试多个可能的数据库路径
    possible_paths = [
        Path(__file__).parent / "course_grading.db",  # backend/course_grading.db
        Path(__file__).parent.parent / "course_grading.db",  # 项目根目录/course_grading.db
        Path("course_grading.db"),  # 当前工作目录
    ]
    
    # 找到所有存在的数据库文件并迁移
    found_dbs = []
    for path in possible_paths:
        if path.exists():
            found_dbs.append(path)
    
    if not found_dbs:
        print(f"数据库文件不存在，尝试过的路径:")
        for path in possible_paths:
            print(f"  - {path.absolute()}")
        return
    
    # 迁移所有找到的数据库
    for db_path in found_dbs:
        print(f"\n处理数据库: {db_path.absolute()}")
        migrate_single_database(db_path)


def migrate_single_database(db_path: Path):
    """迁移单个数据库"""
    
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    
    try:
        # 检查表是否存在
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='grading_results'")
        if not cursor.fetchone():
            print("  grading_results 表不存在，跳过")
            conn.close()
            return
        
        # 检查列是否已存在
        cursor.execute("PRAGMA table_info(grading_results)")
        columns = [row[1] for row in cursor.fetchall()]
        
        if 'manual_scores_json' in columns:
            print("  列 manual_scores_json 已存在，跳过迁移")
            conn.close()
            return
        
        # 添加列
        print("  正在添加 manual_scores_json 列...")
        cursor.execute("""
            ALTER TABLE grading_results 
            ADD COLUMN manual_scores_json TEXT
        """)
        
        conn.commit()
        print("  ✅ 成功添加 manual_scores_json 列")
        
    except Exception as e:
        conn.rollback()
        print(f"  ❌ 迁移失败: {e}")
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    migrate_database()


"""
数据库迁移脚本：添加 manual_scores_json 字段到 grading_results 表
"""
import sys
from pathlib import Path

# Add backend directory to Python path
backend_dir = Path(__file__).parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from sqlalchemy import text, inspect
from app.database import engine, SessionLocal
from app.config import settings
from app.utils.logger import get_logger

logger = get_logger("migration")


def check_column_exists(conn, table_name: str, column_name: str) -> bool:
    """检查列是否存在"""
    inspector = inspect(engine)
    columns = [col['name'] for col in inspector.get_columns(table_name)]
    return column_name in columns


def migrate_add_manual_scores():
    """添加 manual_scores_json 字段到 grading_results 表"""
    db = SessionLocal()
    trans = conn = None
    
    try:
        conn = engine.connect()
        trans = conn.begin()
        
        # 检查字段是否已存在
        inspector = inspect(engine)
        try:
            columns = [col['name'] for col in inspector.get_columns('grading_results')]
            if 'manual_scores_json' in columns:
                logger.info("字段 manual_scores_json 已存在，跳过迁移")
                trans.rollback()
                return
        except Exception as e:
            logger.warning(f"检查字段时出错（表可能不存在）: {str(e)}")
            # 表可能不存在，继续执行
        
        # 获取数据库类型
        db_url = settings.DATABASE_URL
        is_sqlite = 'sqlite' in db_url.lower()
        
        logger.info(f"检测到数据库类型: {'SQLite' if is_sqlite else '其他'}")
        logger.info("开始添加 manual_scores_json 字段...")
        
        # SQLite/PostgreSQL/MySQL 都支持 ALTER TABLE ADD COLUMN
        alter_sql = text("""
            ALTER TABLE grading_results 
            ADD COLUMN manual_scores_json TEXT
        """)
        
        conn.execute(alter_sql)
        trans.commit()
        
        logger.info("成功添加 manual_scores_json 字段")
        
    except Exception as e:
        logger.error(f"迁移失败: {str(e)}", exc_info=True)
        if trans:
            trans.rollback()
        raise
    finally:
        if conn:
            conn.close()
        if db:
            db.close()


if __name__ == "__main__":
    print("=" * 60)
    print("数据库迁移：添加 manual_scores_json 字段")
    print("=" * 60)
    
    try:
        migrate_add_manual_scores()
        print("\n迁移完成！")
    except Exception as e:
        print(f"\n迁移失败: {str(e)}")
        sys.exit(1)


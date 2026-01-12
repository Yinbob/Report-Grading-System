"""
数据库索引迁移脚本
为现有表添加索引以提升查询性能
"""
from sqlalchemy import create_engine, text, inspect
from app.config import settings
from app.database import Base, engine
from app.utils.logger import get_logger

# 导入所有模型以确保表结构被注册
from app.models import user, assignment, submission, grading, teacher_document, batch_task, llm_config, comment_library, audit_log, history_document

logger = get_logger("migration")

def check_table_exists(conn, table_name: str) -> bool:
    """检查表是否存在"""
    inspector = inspect(engine)
    return table_name in inspector.get_table_names()

def add_indexes():
    """为现有表添加索引"""
    # 先确保表已创建
    logger.info("检查数据库表是否存在...")
    with engine.connect() as conn:
        inspector = inspect(engine)
        existing_tables = inspector.get_table_names()
        
        if not existing_tables:
            logger.info("数据库表不存在，正在创建表结构...")
            Base.metadata.create_all(bind=engine)
            logger.info("表结构创建完成")
        else:
            logger.info(f"发现 {len(existing_tables)} 个已存在的表")
    
    # 检查是否为SQLite
    is_sqlite = "sqlite" in settings.DATABASE_URL.lower()
    
    if is_sqlite:
        logger.info("检测到SQLite数据库，使用SQLite语法")
    else:
        logger.info("检测到非SQLite数据库，使用标准SQL语法")
    
    # 定义需要添加索引的表和字段
    indexes = [
        # Submission表索引
        ("submissions", "assignment_id", "idx_submissions_assignment_id"),
        ("submissions", "status", "idx_submissions_status"),
        
        # GradingResult表索引
        ("grading_results", "is_published", "idx_grading_results_is_published"),
        ("grading_results", "total_score", "idx_grading_results_total_score"),
        
        # BatchGradingResult表索引
        ("batch_grading_results", "course_name", "idx_batch_grading_results_course_name"),
        ("batch_grading_results", "total_score", "idx_batch_grading_results_total_score"),
        
        # TeacherDocument表索引
        ("teacher_documents", "course_name", "idx_teacher_documents_course_name"),
    ]
    
    # 执行索引创建
    with engine.connect() as conn:
        inspector = inspect(engine)
        existing_tables = inspector.get_table_names()
        
        success_count = 0
        skip_count = 0
        
        for table_name, column_name, index_name in indexes:
            # 检查表是否存在
            if table_name not in existing_tables:
                logger.warning(f"表 {table_name} 不存在，跳过索引创建")
                skip_count += 1
                continue
            
            # 检查索引是否已存在
            existing_indexes = [idx['name'] for idx in inspector.get_indexes(table_name)]
            if index_name in existing_indexes:
                logger.info(f"索引 {index_name} 已存在，跳过")
                skip_count += 1
                continue
            
            # 创建索引
            index_sql = f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name}({column_name})"
            try:
                conn.execute(text(index_sql))
                conn.commit()
                logger.info(f"成功创建索引: {index_name} ON {table_name}({column_name})")
                success_count += 1
            except Exception as e:
                logger.warning(f"创建索引失败: {index_name}, 错误: {str(e)}")
                conn.rollback()
                skip_count += 1
        
        logger.info(f"索引迁移完成: 成功 {success_count} 个，跳过 {skip_count} 个")

if __name__ == "__main__":
    logger.info("开始添加数据库索引...")
    add_indexes()
    logger.info("索引添加完成！")


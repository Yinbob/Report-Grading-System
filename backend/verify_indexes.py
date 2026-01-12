"""
验证数据库索引是否创建成功
"""
from sqlalchemy import create_engine, inspect
from app.config import settings
from app.database import engine

def verify_indexes():
    """验证索引"""
    inspector = inspect(engine)
    
    # 需要检查的表和索引
    expected_indexes = {
        'submissions': ['idx_submissions_assignment_id', 'idx_submissions_status'],
        'grading_results': ['idx_grading_results_is_published', 'idx_grading_results_total_score'],
        'batch_grading_results': ['idx_batch_grading_results_course_name', 'idx_batch_grading_results_total_score'],
        'teacher_documents': ['idx_teacher_documents_course_name'],
    }
    
    print("=" * 60)
    print("Database Index Verification Report")
    print("=" * 60)
    
    all_passed = True
    for table_name, expected_idx_names in expected_indexes.items():
        if table_name not in inspector.get_table_names():
            print(f"\n[FAIL] Table {table_name} does not exist")
            all_passed = False
            continue
        
        existing_indexes = [idx['name'] for idx in inspector.get_indexes(table_name)]
        print(f"\nTable: {table_name}")
        print(f"  Existing indexes: {existing_indexes}")
        
        for idx_name in expected_idx_names:
            if idx_name in existing_indexes:
                print(f"  [OK] {idx_name} - Created")
            else:
                print(f"  [FAIL] {idx_name} - Not found")
                all_passed = False
    
    print("\n" + "=" * 60)
    if all_passed:
        print("[SUCCESS] All indexes verified!")
    else:
        print("[FAILED] Some indexes are missing")
    print("=" * 60)

if __name__ == "__main__":
    verify_indexes()


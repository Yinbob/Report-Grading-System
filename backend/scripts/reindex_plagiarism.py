import sys
import os
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
os.chdir(backend_dir)

from app.database import SessionLocal
from app.plagiarism.sync_index import reindex_all_history_documents


if __name__ == "__main__":
    db = SessionLocal()
    try:
        count = reindex_all_history_documents(db)
        print(f"重新索引完成，共 {count} 个文档")
    finally:
        db.close()

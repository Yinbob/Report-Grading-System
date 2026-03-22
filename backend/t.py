# clear_history_docs.py
import os
from app.database import SessionLocal
from app.models.history_document import HistoryDocument
from app.plagiarism.sync_index import remove_history_document_index

session = SessionLocal()
try:
    docs = session.query(HistoryDocument).all()
    print("will delete", len(docs), "history documents")
    for d in docs:
        # 删物理文件
        if d.file_path and os.path.exists(d.file_path):
            try:
                os.remove(d.file_path)
            except Exception as e:
                print("remove file failed:", d.file_path, e)
        # 删指纹/向量索引
        try:
            remove_history_document_index(session, str(d.id))
        except Exception as e:
            print("remove index failed:", d.id, e)
        # 删数据库记录
        session.delete(d)
    session.commit()
    print("done")
finally:
    session.close()
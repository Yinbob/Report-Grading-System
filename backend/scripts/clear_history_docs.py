"""
清空历史文档库（物理文件 + 指纹/向量索引 + 数据库记录）。

用法（在仓库任意目录）:
  python backend/scripts/clear_history_docs.py
  python backend/scripts/clear_history_docs.py --yes   # 跳过确认（脚本/CI 用）

注意：不可恢复，请勿在生产环境误跑。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
os.chdir(backend_dir)

from app.database import SessionLocal
from app.models.history_document import HistoryDocument
from app.plagiarism.sync_index import remove_history_document_index


def clear_all_history_documents(*, skip_confirm: bool = False) -> int:
    session = SessionLocal()
    try:
        docs = session.query(HistoryDocument).all()
        count = len(docs)
        if count == 0:
            print("历史文档库为空，无需清理。")
            return 0

        print(f"即将删除 {count} 条历史文档（含磁盘文件与查重索引）。")
        if not skip_confirm:
            answer = input("确认清空？输入 yes 继续: ").strip().lower()
            if answer != "yes":
                print("已取消。")
                return 0

        for d in docs:
            if d.file_path and os.path.exists(d.file_path):
                try:
                    os.remove(d.file_path)
                except OSError as e:
                    print("remove file failed:", d.file_path, e)
            try:
                remove_history_document_index(session, str(d.id))
            except Exception as e:
                print("remove index failed:", d.id, e)
            session.delete(d)

        session.commit()
        print(f"完成，已删除 {count} 条历史文档。")
        return count
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="清空历史文档库（不可恢复）")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="跳过交互确认（仅在你明确知道后果时使用）",
    )
    args = parser.parse_args()
    clear_all_history_documents(skip_confirm=args.yes)


if __name__ == "__main__":
    main()

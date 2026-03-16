"""
一次性迁移：为 user_llm_configs 表添加 request_interval_seconds 列（速率限制）。
在 backend 目录下执行: python add_llm_config_rate_limit_column.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import text
from app.database import engine

def run():
    with engine.connect() as conn:
        if "sqlite" in str(engine.url):
            r = conn.execute(text("PRAGMA table_info(user_llm_configs)"))
            cols = [row[1] for row in r]
            if "request_interval_seconds" in cols:
                print("列 request_interval_seconds 已存在，跳过")
                return
            conn.execute(text("ALTER TABLE user_llm_configs ADD COLUMN request_interval_seconds INTEGER DEFAULT 2"))
            conn.commit()
            print("已添加列 request_interval_seconds")
        else:
            conn.execute(text("ALTER TABLE user_llm_configs ADD COLUMN request_interval_seconds INTEGER DEFAULT 2"))
            conn.commit()
            print("已添加列 request_interval_seconds")

if __name__ == "__main__":
    run()

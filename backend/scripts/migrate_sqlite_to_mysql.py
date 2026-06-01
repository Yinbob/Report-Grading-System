# -*- coding: utf-8 -*-
"""
将本地 SQLite 库中的数据复制到已配置好的 MySQL 库（表结构需已在 MySQL 中建好）。

用法（在 backend 目录下，且已安装 pymysql）::

    pip install pymysql
    python scripts/migrate_sqlite_to_mysql.py ^
      --sqlite course_grading.db ^
      --mysql-url "mysql+pymysql://root:密码@localhost:3306/库名?charset=utf8mb4"

要求：
  - 目标 MySQL 库为空或你可接受本脚本先 TRUNCATE 再导入（加 --truncate）。
  - 源、目标使用同一套 ORM 表结构（与当前代码一致）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from sqlalchemy import create_engine, insert, inspect, text  # noqa: E402

import app.models  # noqa: F401, E402
import app.models.paper_fingerprint  # noqa: F401, E402
from app.database import Base  # noqa: E402


def _sqlite_url(path: Path) -> str:
    p = path.resolve()
    return f"sqlite:///{p.as_posix()}"


def main() -> int:
    ap = argparse.ArgumentParser(description="SQLite -> MySQL 数据复制")
    ap.add_argument(
        "--sqlite",
        type=Path,
        default=_BACKEND / "course_grading.db",
        help="源 SQLite 文件路径（默认 backend/course_grading.db）",
    )
    ap.add_argument(
        "--mysql-url",
        required=True,
        help='目标 MySQL URL，如 mysql+pymysql://root:pass@localhost:3306/mxr?charset=utf8mb4',
    )
    ap.add_argument(
        "--truncate",
        action="store_true",
        help="导入前清空目标库中所有业务表（SET FOREIGN_KEY_CHECKS=0）",
    )
    args = ap.parse_args()

    if not args.sqlite.is_file():
        print("源文件不存在:", args.sqlite, file=sys.stderr)
        return 1

    src = create_engine(_sqlite_url(args.sqlite))
    dst = create_engine(args.mysql_url, pool_pre_ping=True)

    tables = list(Base.metadata.sorted_tables)
    if args.truncate:
        with dst.begin() as conn:
            conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            for t in reversed(tables):
                conn.execute(text(f"TRUNCATE TABLE `{t.name}`"))
            conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        print("已 TRUNCATE 目标表。")

    insp = inspect(dst)
    existing = set(insp.get_table_names())

    total_rows = 0
    with src.connect() as sconn:
        for table in tables:
            if table.name not in existing:
                print("跳过（目标无此表）:", table.name)
                continue
            rows = sconn.execute(table.select()).mappings().all()
            if not rows:
                print("空表跳过:", table.name)
                continue
            dicts = [dict(r) for r in rows]
            with dst.begin() as dconn:
                for i in range(0, len(dicts), 300):
                    chunk = dicts[i : i + 300]
                    dconn.execute(insert(table), chunk)
            n = len(dicts)
            total_rows += n
            print(f"已复制 {table.name}: {n} 行")

    print("完成，总行数约:", total_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

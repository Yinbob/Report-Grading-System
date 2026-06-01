# -*- coding: utf-8 -*-
"""
独立脚本：仅测试 MySQL 是否可连通，不导入项目 app、不启动服务。

直接改下面 MYSQL_INLINE 后运行::

    python scripts/test_mysql_standalone.py

密码优先级（后者仅在前者为空时尝试）：MYSQL_INLINE、环境变量 MYSQL_PASSWORD / MYSQL_PWD、
backend/.env 里 DATABASE_URL（若为 mysql 链接则解析出密码）。也可用 --password 传入。

命令行参数可覆盖对应项（可选）。依赖：pip install pymysql python-dotenv sqlalchemy
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# ========== 在这里填写你的连接信息（本地自用）==========
MYSQL_INLINE = {
    "host": "localhost",
    "port": 3306,
    "user": "root",
    "password": "",  # 在此填写密码；勿将含真实密码的文件提交到公共仓库
    "database": "mxr",
}
# ========================================================


def _load_backend_dotenv() -> None:
    env_path = Path(__file__).resolve().parent.parent / "backend" / ".env"
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path, encoding="utf-8", override=False)
    except ImportError:
        pass


def _password_from_database_url() -> str:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url or "mysql" not in url.lower():
        return ""
    try:
        from sqlalchemy.engine.url import make_url

        pw = make_url(url).password
        return str(pw) if pw is not None else ""
    except Exception:
        return ""


def main() -> int:
    _load_backend_dotenv()
    m = MYSQL_INLINE
    default_password = (
        (m.get("password") or "")
        or os.environ.get("MYSQL_PWD")
        or os.environ.get("MYSQL_PASSWORD")
        or _password_from_database_url()
        or ""
    )
    p = argparse.ArgumentParser(description="独立测试 MySQL 连接")
    p.add_argument("--host", default=m["host"])
    p.add_argument("--port", type=int, default=int(m["port"]))
    p.add_argument("--user", default=m["user"])
    p.add_argument("--password", default=default_password)
    p.add_argument("--database", default=m.get("database") or "")
    args = p.parse_args()

    if not args.database:
        print("错误：请在 MYSQL_INLINE 里填写 database，或传 --database", file=sys.stderr)
        return 2

    try:
        import pymysql
    except ImportError:
        print("错误：未安装 pymysql，请执行: pip install pymysql", file=sys.stderr)
        return 2

    print(f"尝试连接 {args.user}@{args.host}:{args.port}/{args.database} ...")
    try:
        conn = pymysql.connect(
            host=args.host,
            port=args.port,
            user=args.user,
            password=args.password,
            database=args.database,
            connect_timeout=10,
            charset="utf8mb4",
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT VERSION() AS v, DATABASE() AS db")
                row = cur.fetchone()
            print("成功：已连接 MySQL")
            if row:
                print(f"  VERSION() = {row[0]}")
                print(f"  DATABASE() = {row[1]}")
        finally:
            conn.close()
    except Exception as e:
        err = str(e)
        print(f"失败：{e}", file=sys.stderr)
        if "1045" in err or "Access denied" in err:
            print(
                "  说明：服务器要求密码，但当前以空密码连接。请在 MYSQL_INLINE 填写 password，"
                "或设置 MYSQL_PASSWORD，或传 --password，或让 backend/.env 的 DATABASE_URL 为带密码的 MySQL 地址。",
                file=sys.stderr,
            )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""
独立脚本：根据 backend/.env 中的 DATABASE_URL 连接数据库，判断库里是否有数据。

用法（在仓库根目录）::

    python scripts/check_db_has_data.py
    python scripts/check_db_has_data.py --help

类 mysql 客户端的传统参数（不必写 DATABASE_URL）::

    python scripts/check_db_has_data.py -h localhost -P 3306 -u root -D mxr -p
    python scripts/check_db_has_data.py -h 127.0.0.1 -u root -D mxr --password 你的密码

仅想给 .env 里的 DATABASE_URL 补交互密码时::

    python scripts/check_db_has_data.py -p

未设置 DATABASE_URL 且未传 -h/-u/-D 时，默认尝试 backend/course_grading.db（SQLite）。
连接 MySQL 时会额外打印主机、库名、Server 版本、库默认字符集，
并扫描 information_schema 列出仍非 utf8mb4 的字符串列（便于对照 gbk 库默认）。

依赖：pip install sqlalchemy python-dotenv pymysql（MySQL 时）
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
ENV_PATH = BACKEND / ".env"
DEFAULT_SQLITE = BACKEND / "course_grading.db"


def _load_dotenv() -> None:
    if not ENV_PATH.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(ENV_PATH, encoding="utf-8", override=False)
    except ImportError:
        print("提示: 未安装 python-dotenv，将只使用环境变量中的 DATABASE_URL。", file=sys.stderr)


def _database_url() -> str:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if url:
        return url
    if DEFAULT_SQLITE.is_file():
        return f"sqlite:///{DEFAULT_SQLITE.as_posix()}"
    return f"sqlite:///{DEFAULT_SQLITE.as_posix()}"


def _build_mysql_url(host: str, port: int, user: str, database: str, password: str | None) -> str:
    u = quote_plus(user)
    if password is None or password == "":
        auth = f"{u}@"
    else:
        auth = f"{u}:{quote_plus(password)}@"
    return (
        f"mysql+pymysql://{auth}{host}:{port}/{quote_plus(database)}?charset=utf8mb4"
    )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="检查数据库是否有数据；支持 .env 的 DATABASE_URL 或类 mysql 的 -h/-P/-u/-D/-p。",
        add_help=False,
    )
    p.add_argument("--help", action="help", help="显示帮助并退出")
    p.add_argument(
        "-h",
        "--host",
        dest="mysql_host",
        metavar="HOST",
        default=None,
        help="MySQL 主机（与 -u、-D 联用；等同 mysql -h）",
    )
    p.add_argument(
        "-P",
        "--port",
        dest="mysql_port",
        type=int,
        default=3306,
        metavar="PORT",
        help="MySQL 端口，默认 3306（等同 mysql -P）",
    )
    p.add_argument(
        "-u",
        "--user",
        dest="mysql_user",
        metavar="USER",
        default=None,
        help="MySQL 用户（等同 mysql -u）",
    )
    p.add_argument(
        "-D",
        "--database",
        dest="mysql_database",
        metavar="DB",
        default=None,
        help="数据库名（等同 mysql -D）",
    )
    p.add_argument(
        "-p",
        "--password-prompt",
        action="store_true",
        help="交互输入密码（不回显，等同 mysql -p）",
    )
    p.add_argument(
        "--password",
        dest="mysql_password",
        default=None,
        metavar="PWD",
        help="直接传密码（会留在 shell 历史，不推荐；与 -p 同时存在时以 --password 为准）",
    )
    return p.parse_args(argv)


def _url_set_password(u, password: str | None):
    pw = password if password else None
    if hasattr(u, "set"):
        return u.set(password=pw)
    return u._replace(password=pw)


def _resolve_database_url(args: argparse.Namespace) -> str | None:
    env_url = (os.environ.get("DATABASE_URL") or "").strip()
    cli_conn = (
        args.mysql_host is not None
        or args.mysql_user is not None
        or args.mysql_database is not None
        or args.mysql_password is not None
        or args.password_prompt
    )

    if cli_conn and (
        args.mysql_host is not None or args.mysql_user is not None or args.mysql_database is not None
    ):
        host = args.mysql_host or "localhost"
        user = args.mysql_user
        database = args.mysql_database
        if not user or not database:
            print(
                "使用 -h/-u/-D 传统方式时，请至少指定 -u 与 -D（-h 可省略，默认为 localhost）。",
                file=sys.stderr,
            )
            return None
        pw: str | None
        if args.mysql_password is not None:
            pw = args.mysql_password
        elif args.password_prompt:
            pw = getpass.getpass("MySQL 密码: ")
        else:
            pw = os.environ.get("MYSQL_PASSWORD") or os.environ.get("MYSQL_PWD") or ""
            if pw == "":
                print("提示: 未传 -p/--password，将使用空密码连接。", file=sys.stderr)
        return _build_mysql_url(host, args.mysql_port, user, database, pw)

    if args.password_prompt and env_url and "mysql" in env_url.split(":", 1)[0].lower():
        try:
            from sqlalchemy.engine.url import make_url

            u = make_url(env_url)
            pw = getpass.getpass("MySQL 密码: ")
            u2 = _url_set_password(u, pw)
            return u2.render_as_string(hide_password=False)
        except Exception as e:
            print(f"无法把密码合并进 DATABASE_URL: {e}", file=sys.stderr)
            return None

    if args.password_prompt and not env_url:
        print("使用 -p 时请先设置环境变量 DATABASE_URL，或同时指定 -h -u -D。", file=sys.stderr)
        return None

    if args.mysql_password is not None and not (
        args.mysql_host or args.mysql_user or args.mysql_database
    ):
        print("单独使用 --password 无意义；请配合 -u/-D/-h 或把密码写在 DATABASE_URL 中。", file=sys.stderr)
        return None

    if args.password_prompt:
        print(
            "当前 DATABASE_URL 不是 MySQL，不能用 -p 仅补密码；请改用 -h -u -D -p。",
            file=sys.stderr,
        )
        return None

    return _database_url()


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    _load_dotenv()
    args = _parse_args(argv)
    url = _resolve_database_url(args)
    if url is None:
        return 2
    masked = url
    if "@" in masked and "://" in masked:
        try:
            head, tail = masked.split("://", 1)
            if "@" in tail:
                creds, hostpart = tail.rsplit("@", 1)
                if ":" in creds:
                    user, _ = creds.split(":", 1)
                    masked = f"{head}://{user}:***@{hostpart}"
        except Exception:
            pass

    connect_args: dict = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    try:
        from sqlalchemy import create_engine, inspect, text
        from sqlalchemy import exc as sa_exc
        from sqlalchemy.engine.url import make_url
    except ImportError:
        print("请先安装: pip install sqlalchemy", file=sys.stderr)
        return 2

    try:
        engine = create_engine(url, connect_args=connect_args)
    except Exception as e:
        print(f"无法创建引擎: {e}", file=sys.stderr)
        return 2

    is_mysql = engine.dialect.name == "mysql"
    print("========== 数据库类型 ==========")
    if is_mysql:
        u = make_url(url)
        host = u.host or "localhost"
        port = u.port or 3306
        dbname = u.database or "(未指定库名)"
        login_user = u.username or "(未在 URL 中指定用户)"
        pw = u.password
        pw_empty = pw is None or pw == ""
        print(f"MySQL")
        print(f"  主机: {host}:{port}")
        print(f"  库名: {dbname}")
        print(f"  登录用户: {login_user}")
        if pw_empty:
            print(
                "  密码: 空（DATABASE_URL 里用户与 @ 之间无密码，例如 mysql+pymysql://root@... 或 root:@...）"
                " — MySQL 若为该用户允许空密码，即可连通；生产环境应设置强密码。"
            )
        else:
            print("  密码: 已在连接串中配置（输出中已脱敏）")
        try:
            with engine.connect() as c:
                ver = c.execute(text("SELECT VERSION()")).scalar_one()
                row = c.execute(
                    text("SELECT @@character_set_database, @@collation_database")
                ).one()
                print(f"  Server 版本: {ver}")
                print(f"  库默认字符集: {row[0]}  排序规则: {row[1]}")
                print(
                    "  说明: 库默认只影响「未显式指定字符集」的新列；"
                    "连接串 charset=utf8mb4 是会话与写入编码，与 @@character_set_database 可以不同。"
                )
                q_cols = text(
                    """
                    SELECT TABLE_NAME, COLUMN_NAME, CHARACTER_SET_NAME, COLLATION_NAME
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND DATA_TYPE IN (
                          'varchar', 'char', 'tinytext', 'text', 'mediumtext', 'longtext'
                      )
                      AND CHARACTER_SET_NAME IS NOT NULL
                      AND CHARACTER_SET_NAME NOT IN ('utf8mb4', 'binary')
                    ORDER BY TABLE_NAME, ORDINAL_POSITION
                    LIMIT 40
                    """
                )
                bad = list(c.execute(q_cols).fetchall())
                print("  列级字符集（仍非 utf8mb4 的字符串列，最多 40 条）:")
                if not bad:
                    print("    （无 — 字符串列均为 utf8mb4，或无可变字符集类型）")
                else:
                    for tname, cname, cset, coll in bad:
                        print(f"    {tname}.{cname}  {cset} / {coll}")
                    extra = c.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM information_schema.COLUMNS
                            WHERE TABLE_SCHEMA = DATABASE()
                              AND DATA_TYPE IN (
                                  'varchar', 'char', 'tinytext', 'text',
                                  'mediumtext', 'longtext'
                              )
                              AND CHARACTER_SET_NAME IS NOT NULL
                              AND CHARACTER_SET_NAME NOT IN ('utf8mb4', 'binary')
                            """
                        )
                    ).scalar_one()
                    if int(extra) > len(bad):
                        print(f"    … 另有 {int(extra) - len(bad)} 列未列出（已截断）")
        except sa_exc.OperationalError as e:
            print(f"MySQL 连接失败: {e}", file=sys.stderr)
            return 2
        except Exception as e:
            print(f"MySQL 元数据查询失败: {e}", file=sys.stderr)
            return 2
    else:
        print(f"非 MySQL（当前 dialect: {engine.dialect.name}）")
        print("  若要看 MySQL 统计，请在 backend/.env 设置 DATABASE_URL=mysql+pymysql://用户:密码@主机:端口/库名?charset=utf8mb4")
    print("================================")
    print()

    try:
        insp = inspect(engine)
    except sa_exc.OperationalError as e:
        print(f"数据库连接失败: {e}", file=sys.stderr)
        return 2
    names = [n for n in insp.get_table_names() if n != "sqlite_sequence"]
    if not names:
        print(f"连接: {masked}")
        print("库中没有任何业务表（或尚未建表）。")
        print("结论: 空库（无表）")
        return 0

    rows_by_table: list[tuple[str, int]] = []
    total = 0
    with engine.connect() as conn:
        for name in sorted(names):
            q = text(f'SELECT COUNT(*) AS c FROM "{name}"' if url.startswith("sqlite") else f"SELECT COUNT(*) AS c FROM `{name}`")
            try:
                c = int(conn.execute(q).scalar_one())
            except Exception as e:
                print(f"  表 {name}: 计数失败 ({e})")
                continue
            rows_by_table.append((name, c))
            total += c

    print(f"连接串（脱敏）: {masked}")
    print(f"表数量: {len(rows_by_table)}")
    for name, c in rows_by_table:
        print(f"  {name}: {c} 行")
    meta_tables = {"alembic_version", "users", "user_llm_configs"}
    content_total = sum(c for n, c in rows_by_table if n not in meta_tables)
    print("---")
    if total == 0:
        print("结论: 有表结构，但所有表行数均为 0（空库）。")
    elif content_total == 0:
        print("结论: 无作业/批改/文档等业务数据（可能仅有迁移版本、账号或 LLM 配置）。")
    else:
        print(f"结论: 存在业务数据（作业、批改、文档等相关表合计约 {content_total} 行）。")

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

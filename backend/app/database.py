"""
Database connection and session management
"""
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from app.config import settings

_connect_args = {}
if "sqlite" in settings.DATABASE_URL:
    _connect_args["check_same_thread"] = False
elif "mysql" in settings.DATABASE_URL.lower():
    _connect_args.setdefault("charset", "utf8mb4")

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=_connect_args,
)

if "mysql" in settings.DATABASE_URL.lower():

    @event.listens_for(engine, "connect")
    def _mysql_client_charset(dbapi_conn, connection_record):
        cur = dbapi_conn.cursor()
        cur.execute("SET NAMES utf8mb4 COLLATE utf8mb4_unicode_ci")
        cur.close()


if "sqlite" in settings.DATABASE_URL:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, connection_record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def utc_now() -> datetime:
    """ORM 插入/更新时使用；避免 MySQL 5.5 对 DATETIME 的 DEFAULT CURRENT_TIMESTAMP 限制。"""
    return datetime.now(timezone.utc)


def get_db():
    """Dependency for getting database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


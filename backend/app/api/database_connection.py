"""
教师端：可选将 DATABASE_URL 切换为 MySQL（写入 backend/.env），并支持连通性测试。

默认未写 DATABASE_URL 时由 Settings 使用 backend/course_grading.db 的 SQLite。
修改 DATABASE_URL 后须重启后端进程才会使用新库；本接口不热切换 engine。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Tuple
from urllib.parse import quote_plus

import os
import sys
import time

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.config import settings
from app.utils.logger import get_logger
from app.schemas.database_connection import (
    DatabaseConnectionPayload,
    DatabaseConnectionSaveResult,
    DatabaseConnectionStatus,
    DatabaseConnectionTestResult,
)

router = APIRouter(prefix="/api/database-connection", tags=["database-connection"])

# __file__ = backend/app/api/database_connection.py → backend 目录需 parent×3
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
_ENV_PATH = _BACKEND_DIR / ".env"
_LABEL_KEY = "DATABASE_CONNECTION_LABEL"
_logger = get_logger("database_connection")


def _read_env_file() -> dict[str, str]:
    if not _ENV_PATH.is_file():
        return {}
    out: dict[str, str] = {}
    text = _ENV_PATH.read_text(encoding="utf-8").lstrip("\ufeff")
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        key = k.strip()
        val = v.strip().strip('"').strip("'")
        out[key] = val
    return out


def _mask_database_url(url: str) -> str:
    try:
        u = make_url(url)
        return u.render_as_string(hide_password=True)
    except Exception:
        return "***"


def _reuse_password_if_same_target(p: DatabaseConnectionPayload) -> str:
    """未填密码时，若与当前 DATABASE_URL 指向同一实例且库名一致，则沿用已保存的密码。"""
    if p.password:
        return p.password
    try:
        cur = make_url(settings.DATABASE_URL)
    except Exception:
        return ""
    if "mysql" not in settings.DATABASE_URL.lower():
        return ""
    same = (
        (cur.host or "").lower() == (p.host or "").lower()
        and int(cur.port or 3306) == int(p.port)
        and (cur.username or "") == (p.username or "")
        and (cur.database or "") == (p.database or "").strip()
    )
    if same and cur.password is not None:
        return str(cur.password)
    return ""


def _build_mysql_url(p: DatabaseConnectionPayload, plain_password: str) -> str:
    user = quote_plus(p.username or "")
    pw = quote_plus(plain_password or "")
    db = (p.database or "").strip()
    if not db:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="database 不能为空")
    host = (p.host or "localhost").strip()
    return (
        f"mysql+pymysql://{user}:{pw}@{host}:{int(p.port)}/{db}?charset=utf8mb4"
    )


def _parse_status_from_url(url: str) -> Tuple[str, Optional[str], Optional[int], Optional[str], Optional[str]]:
    if "sqlite" in url.lower():
        return "sqlite", None, None, None, None
    if "mysql" in url.lower():
        try:
            u = make_url(url)
            return (
                "mysql",
                u.host,
                int(u.port or 3306),
                u.username,
                u.database,
            )
        except Exception:
            return "mysql", None, None, None, None
    return "other", None, None, None, None


def _quote_env_value(value: str) -> str:
    """.env 中带 ?、&、# 的 URL 必须用引号，否则会被截断或误解析。"""
    if value.startswith('"') and value.endswith('"'):
        return value
    esc = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{esc}"'


def _upsert_env_line(key: str, value: str, lines: list[str]) -> list[str]:
    """
    删除文件中所有同名键行后插入一行新值，避免 BOM/空格导致「匹配失败 → 追加第二行」而 dotenv 仍读首行 sqlite。
    """
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    out = [ln for ln in lines if not pattern.match(ln)]
    quoted = _quote_env_value(value)
    insert_at = 0
    for i, ln in enumerate(out):
        s = ln.strip()
        if s.startswith("#") and ("数据库" in s or "DATABASE" in s.upper()):
            insert_at = i + 1
            break
    out.insert(insert_at, f"{key}={quoted}")
    return out


def _restart_process_after_response() -> None:
    """在 HTTP 响应已发出后执行，用当前解释器重新拉起同一命令行（效果等同手动关掉再运行 run.py）。"""
    time.sleep(0.6)
    exe = sys.executable
    if len(sys.argv) > 1:
        argv = [exe] + sys.argv[1:]
    else:
        argv = [exe] + sys.argv
    try:
        os.execv(argv[0], argv)
    except OSError:
        pass


def _write_env_database_config(
    database_url: str,
    connection_name: Optional[str],
) -> None:
    if _ENV_PATH.exists():
        body = _ENV_PATH.read_text(encoding="utf-8").lstrip("\ufeff")
        lines = body.splitlines()
    else:
        lines = []
    lines = _upsert_env_line("DATABASE_URL", database_url, lines)
    if connection_name and connection_name.strip():
        lines = _upsert_env_line(_LABEL_KEY, connection_name.strip(), lines)
    text = "\n".join(lines) + "\n"
    tmp = _ENV_PATH.parent / f"{_ENV_PATH.name}.new"
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(_ENV_PATH)
    _logger.info(
        "已更新 %s 中 DATABASE_URL（协议前缀: %s）",
        _ENV_PATH.resolve(),
        database_url.split("://", 1)[0] if "://" in database_url else database_url[:32],
    )


@router.get("", response_model=DatabaseConnectionStatus)
async def get_database_connection_status():
    url = settings.DATABASE_URL
    engine_kind, host, port, username, database = _parse_status_from_url(url)
    env = _read_env_file()
    label = env.get(_LABEL_KEY)
    return DatabaseConnectionStatus(
        engine=engine_kind,
        connection_name=label,
        host=host,
        port=port,
        username=username,
        database=database,
        database_url_masked=_mask_database_url(url) if url else None,
    )


@router.post("/test", response_model=DatabaseConnectionTestResult)
async def test_database_connection(body: DatabaseConnectionPayload):
    plain = body.password if body.password else _reuse_password_if_same_target(body)
    url = _build_mysql_url(body, plain)
    try:
        eng = create_engine(url, pool_pre_ping=True)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        return DatabaseConnectionTestResult(ok=False, message=f"连接失败：{e}")
    return DatabaseConnectionTestResult(ok=True, message="连接成功，可保存配置。")


@router.post("", response_model=DatabaseConnectionSaveResult)
async def save_database_connection(
    body: DatabaseConnectionPayload,
    background_tasks: BackgroundTasks,
):
    merged_pw = body.password if body.password else _reuse_password_if_same_target(body)
    test_body = body.model_copy(update={"password": merged_pw, "restart_after_save": False})
    test = await test_database_connection(test_body)
    if not test.ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=test.message)
    url = _build_mysql_url(body, merged_pw)
    try:
        _write_env_database_config(url, body.connection_name or None)
    except OSError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"写入 .env 失败：{e}",
        ) from e
    will_restart = bool(body.restart_after_save)
    if will_restart:
        background_tasks.add_task(_restart_process_after_response)
        msg = (
            "已写入 backend/.env。约 1 秒内将自动重启本后端进程以加载新 DATABASE_URL；"
            "若未自动起来或端口仍被占用，请手动结束进程后再运行 run.py。"
        )
    else:
        msg = "已写入 backend/.env 中的 DATABASE_URL。请手动重启后端（uvicorn / run.py）后生效。"
    return DatabaseConnectionSaveResult(
        ok=True,
        message=msg,
        database_url_masked=_mask_database_url(url),
        will_restart=will_restart,
    )

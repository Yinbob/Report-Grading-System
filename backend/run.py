"""
Run script for development
"""
import os
import sys
from pathlib import Path

if __name__ == "__main__":
    backend_dir = Path(__file__).resolve().parent
    os.chdir(backend_dir)
    env_file = backend_dir / ".env"
    if env_file.exists():
        try:
            from dotenv import load_dotenv

            # 与 app.config 一致：.env 覆盖环境里残留的 DATABASE_URL（便于本机固定用 SQLite 或 MySQL）
            load_dotenv(env_file, encoding="utf-8", override=True)
        except ImportError:
            pass
    # 必须在导入 faiss / torch 之前设置：faiss 与 transformers 的 OpenMP 线程并发冲突会导致
    # SentenceTransformer.encode 永久挂起（表现为历史文档入库后向量索引为空、查重比对篇数为 0）。
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    cache = os.getenv("HF_HUB_CACHE", "D:/huggingface/hub")
    os.environ.setdefault("HF_HUB_CACHE", cache)
    os.environ.setdefault("TRANSFORMERS_OFFLINE", os.getenv("TRANSFORMERS_OFFLINE", "1"))
    os.environ.setdefault("HF_HUB_OFFLINE", os.getenv("HF_HUB_OFFLINE", "1"))

    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)

    if os.getenv("SKIP_ALEMBIC", "").strip().lower() not in ("1", "true", "yes"):
        try:
            _du = os.getenv("DATABASE_URL", "")
            _pfx = _du.split("://", 1)[0] if "://" in _du else ("(未设置)" if not _du else _du[:24])
            print(f"[run.py] 迁移将使用的 DATABASE_URL 协议: {_pfx}", file=sys.stderr)

            from alembic.config import Config
            from alembic import command

            ini_path = backend_dir / "alembic.ini"
            cfg = Config(str(ini_path))
            cfg.set_main_option("script_location", str((backend_dir / "alembic").resolve()))
            command.upgrade(cfg, "head")
        except Exception as e:
            import traceback

            print(f"警告: 数据库迁移未执行成功: {e}", file=sys.stderr)
            traceback.print_exc()

    import uvicorn

    # 只监视 app/：避免教师端「保存数据库配置」写入 backend/.env 时 WatchFiles 立刻重载，
    # 把正在返回的 POST 连接掐断，前端 axios 一直转圈直到超时。
    _reload_dirs = [str(backend_dir / "app")]

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        reload_dirs=_reload_dirs,
        log_level="info",
        timeout_keep_alive=300,  # 增加keep-alive超时时间
        limit_concurrency=100,  # 限制并发连接数
        # 勿设 limit_max_requests：快检轮询约每 3.5s 一次，1000 次约 58 分钟会触发进程退出
    )


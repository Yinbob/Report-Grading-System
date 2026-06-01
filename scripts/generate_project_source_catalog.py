# -*- coding: utf-8 -*-
"""一次性脚本：扫描仓库内源码与关键配置，生成 docs/项目源码全览.md（内容与磁盘一致）。"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "项目源码全览.md"

SKIP_DIR_NAMES = {
    "node_modules",
    "__pycache__",
    ".git",
    "venv",
    ".venv",
    "dist",
    "build",
    ".vite",
    "uploads",
    "agent-transcripts",
    ".cursor",
}

SKIP_FILES = {
    "package-lock.json",
}

# 扩展名 -> markdown 语言标签
EXT_LANG = {
    ".py": "python",
    ".jsx": "jsx",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".css": "css",
    ".html": "html",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".ini": "ini",
    ".toml": "toml",
    ".mako": "mako",
    ".md": "markdown",
    "": "text",
}


def should_skip_dir(path: Path) -> bool:
    parts = set(path.parts)
    if parts & SKIP_DIR_NAMES:
        return True
    return False


def iter_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dp = Path(dirpath)
        # prune
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith(".")]
        if should_skip_dir(dp.relative_to(ROOT)):
            continue
        for name in filenames:
            if name in SKIP_FILES:
                continue
            if name.startswith(".") and name != ".env.example":
                continue
            p = dp / name
            rel = p.relative_to(ROOT)
            if rel.as_posix() == "docs/项目源码全览.md":
                continue
            # 根 README 已全文收录于上文「摘自 README.md」，不再重复输出
            if rel.as_posix() == "README.md":
                continue
            if rel.parts[0] == "docs" and name != OUT.name:
                # 跳过已有 docs 下其他 md，避免把论文/图表等一并塞进「代码全览」
                if name.endswith(".md"):
                    continue
            suf = p.suffix.lower()
            extra_names = {
                "requirements.txt",
                "pytest.ini",
                "Dockerfile",
                "alembic.ini",
                ".env.example",
            }
            if suf not in EXT_LANG and name not in extra_names:
                continue
            if name == "Dockerfile" or name == ".env.example":
                suf = ""
            if name == "alembic.ini":
                suf = ".ini"
            yield p, rel, suf


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(iter_files(), key=lambda x: str(x[1]).replace("\\", "/").lower())

    readme_path = ROOT / "README.md"
    readme_block = ""
    if readme_path.is_file():
        readme_body = readme_path.read_text(encoding="utf-8").rstrip()
        readme_block = (
            "\n## 仓库说明（摘自 `README.md`，与磁盘一致）\n\n"
            "以下为仓库根目录 `README.md` 的完整原文，便于在单文件内对照功能与运行方式。\n\n"
            f"```markdown\n{readme_body}\n```\n"
        )

    lines: list[str] = []
    lines.append("# 项目源码全览（自动生成，与磁盘一致）\n")
    lines.append("\n本文档由 `scripts/generate_project_source_catalog.py` 根据仓库内文件**逐字**生成。")
    lines.append("不含捏造路径或虚构代码；超大二进制与 `node_modules` / `uploads` / `package-lock.json` 等已排除。")
    lines.append("重新生成命令：`python scripts/generate_project_source_catalog.py`（在仓库根目录执行）。")
    lines.append(readme_block)
    lines.append("---\n")
    lines.append("## 文件清单（按路径排序）\n")
    for _p, rel, _suf in files:
        lines.append(f"- `{rel.as_posix()}`")
    lines.append("\n---\n")

    for p, rel, suf in files:
        lang = EXT_LANG.get(suf, "text")
        if p.name == "requirements.txt":
            lang = "text"
        if p.name == "pytest.ini":
            lang = "ini"
        try:
            raw = p.read_bytes()
        except OSError as e:
            lines.append(f"\n## `{rel.as_posix()}`\n\n*读取失败: {e}*\n")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("utf-8", errors="replace")
        nlines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
        lines.append(f"\n## `{rel.as_posix()}`（约 {nlines} 行）\n")
        lines.append(f"\n```{lang}\n{text.rstrip()}\n```\n")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {OUT} ({len(files)} files)")


if __name__ == "__main__":
    main()

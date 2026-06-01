"""
本地调试脚本：运行 DocumentStructureConverter 的“预处理 + 结构化提取”。

用法（在 backend 目录）：
  python run_preprocess.py "C:\path\to\file.docx"
  python run_preprocess.py "C:\path\to\file.doc" --filename "原始文件名.doc"

输出：
  - 控制台打印：锚点裁切信息、section 列表与各自内容长度
  - 自动生成：uploads/preprocessed/preprocessed_*.docx（由 structure_converter 内部保存）
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import os
import shutil
from pathlib import Path
from typing import Optional


def _latest_preprocessed_docx(dir_path: Path) -> Optional[Path]:
    if not dir_path.exists():
        return None
    files = list(dir_path.glob("preprocessed_*.docx"))
    if not files:
        return None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0]


def _ensure_under_uploads(file_path: str) -> str:
    """
    预处理链路会做路径安全校验：仅允许读取 UPLOAD_DIR（默认 ./uploads）目录下的文件。
    本脚本用于本地调试：如果传入路径不在 uploads 下，则自动复制到 uploads/_local_debug 再处理。
    """
    from app.config import settings

    uploads_dir = Path(settings.UPLOAD_DIR).resolve()
    src = Path(file_path).resolve()

    try:
        src.relative_to(uploads_dir)
        return str(src)
    except Exception:
        pass

    # 对 .doc：先复制进 uploads/_local_debug，再用 FileProcessor 做 .doc -> .docx 转换并保存回 uploads/_local_debug
    if src.suffix.lower() == ".doc":
        from app.core.file_processor.processor import FileProcessor

        fp = FileProcessor()
        dst_dir = uploads_dir / "_local_debug"
        dst_dir.mkdir(parents=True, exist_ok=True)
        tmp_doc = dst_dir / src.name
        if not tmp_doc.exists():
            shutil.copy2(src, tmp_doc)

        content = tmp_doc.read_bytes()
        # 注意：save_file 会在 subfolder 下保存，并在必要时转换为 .docx
        try:
            saved = asyncio.run(fp.save_file(content, tmp_doc.name, subfolder="_local_debug"))
        except RuntimeError:
            # 兼容已存在事件循环的场景（少见）
            loop = asyncio.get_event_loop()
            saved = loop.run_until_complete(fp.save_file(content, tmp_doc.name, subfolder="_local_debug"))
        return str(Path(saved).resolve())

    dst_dir = uploads_dir / "_local_debug"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    if not dst.exists():
        shutil.copy2(src, dst)
    return str(dst.resolve())


def main() -> int:
    # 确保相对路径（尤其是 UPLOAD_DIR=./uploads）以 backend 目录为基准解析
    os.chdir(Path(__file__).resolve().parent)

    parser = argparse.ArgumentParser()
    parser.add_argument("file_path", nargs="?", help="待预处理的 .doc/.docx 文件路径（可选，不传则用脚本内默认路径）")
    parser.add_argument(
        "--filename",
        default=None,
        help="用于标题/元数据解析的文件名（可选；不传则取路径 basename）",
    )
    args = parser.parse_args()

    # 默认给一个你当前在排查的样例文件路径；你可以直接改这里
    default_path = r"C:\Users\lenovo\Desktop\dwl\作业2025\2025学科前沿-2025319020108-刘晓鹏-基于代码的开源软件漏洞感知技术综述.doc"
    file_path = os.path.abspath(args.file_path or default_path)
    filename = args.filename or os.path.basename(file_path)

    from app.core.document_structure.structure_converter import DocumentStructureConverter

    pre_dir = Path("uploads") / "preprocessed"
    before_latest = _latest_preprocessed_docx(pre_dir)

    # 全新的导出目录：只用于本地调试输出，不参与系统运行逻辑
    from datetime import datetime

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    export_dir = Path(__file__).resolve().parent / "_local_preprocess_outputs" / ts
    export_dir.mkdir(parents=True, exist_ok=True)

    # 关键：如果文件不在 uploads 下，会被安全校验挡住；这里自动复制进 uploads/_local_debug
    file_path = _ensure_under_uploads(file_path)
    # 额外保存一份“用于处理的 docx”（不会影响系统，仅拷贝）
    try:
        shutil.copy2(file_path, export_dir / Path(file_path).name)
    except Exception:
        pass

    conv = DocumentStructureConverter()
    data = asyncio.run(conv.convert_to_structured_data(file_path, filename))

    meta = data.get("metadata", {}) if isinstance(data, dict) else {}
    sections = data.get("sections", {}) if isinstance(data, dict) else {}

    print("=== preprocess result ===")
    print("file_path:", file_path)
    print("filename:", filename)
    print("meta.total_paragraphs:", meta.get("total_paragraphs"))
    print("meta.total_tables:", meta.get("total_tables"))
    print("meta:", {k: meta.get(k) for k in ("paper_body_anchor_applied",) if k in meta})
    print("sections:", len(sections))
    for k in list(sections.keys()):
        v = sections.get(k)
        if isinstance(v, dict):
            content = v.get("content")
            ln = len(content) if isinstance(content, str) else 0
            print(f"- {k}: content_len={ln}")
        elif isinstance(v, str):
            print(f"- {k}: len={len(v)}")
        else:
            print(f"- {k}: type={type(v).__name__}")

    after_latest = _latest_preprocessed_docx(pre_dir)
    if after_latest and after_latest != before_latest:
        print("saved_preprocessed_docx:", str(after_latest))
        # 额外拷贝一份预处理 docx 到全新目录，方便你打开核对（不影响系统）
        try:
            shutil.copy2(after_latest, export_dir / after_latest.name)
        except Exception:
            pass
    else:
        # 兜底：按时间戳模式找一下最近文件
        candidates = sorted(
            glob.glob(str(pre_dir / "preprocessed_*.docx")),
            key=lambda p: os.path.getmtime(p),
            reverse=True,
        )
        if candidates:
            print("latest_preprocessed_docx:", candidates[0])
        else:
            print("latest_preprocessed_docx: (not found)")

    # 额外导出：把“转成 docx 后的全文内容（段落+表格）”写到一个 txt 文件，方便你自己查看/比对
    try:
        from docx import Document
        import zipfile
        from io import BytesIO
        import re

        dump_path = export_dir / f"dump_converted_{Path(file_path).stem}.txt"

        d = Document(file_path)
        with dump_path.open("w", encoding="utf-8") as f:
            f.write(f"file_path: {file_path}\n")
            f.write(f"filename: {filename}\n")
            f.write(f"paragraphs: {len(d.paragraphs)}\n")
            f.write(f"tables: {len(d.tables)}\n")
            f.write("\n=== paragraphs ===\n")
            for i, p in enumerate(d.paragraphs):
                t = (p.text or "").replace("\r", "").strip()
                if not t:
                    continue
                f.write(f"[p{i}] {t}\n")

            f.write("\n=== tables (raw cell text) ===\n")
            for ti, tbl in enumerate(d.tables):
                f.write(f"\n[table{ti}] rows={len(tbl.rows)} cols={len(tbl.columns)}\n")
                for ri, row in enumerate(tbl.rows):
                    cells = []
                    for c in row.cells:
                        ct = " ".join(x.text.strip() for x in c.paragraphs if x.text.strip())
                        cells.append(ct)
                    f.write(f"  [r{ri}] " + " | ".join(cells) + "\n")

            # 同步导出脚注/尾注（很多文档的参考文献在 endnotes.xml 里）
            try:
                data = Path(file_path).read_bytes()
                with zipfile.ZipFile(BytesIO(data), "r") as zf:
                    foot = zf.read("word/footnotes.xml").decode("utf-8", errors="replace") if "word/footnotes.xml" in zf.namelist() else ""
                    end = zf.read("word/endnotes.xml").decode("utf-8", errors="replace") if "word/endnotes.xml" in zf.namelist() else ""

                def xml_to_text(xml: str) -> str:
                    xml = xml.replace("\u00a0", " ")
                    xml = re.sub(r"<w:tab\\b[^>]*/>", "\t", xml)
                    xml = re.sub(r"</w:p>", "\n", xml)
                    xml = re.sub(r"</w:tr>", "\n", xml)
                    xml = re.sub(r"</w:tc>", " ", xml)
                    xml = re.sub(r"<[^>]+>", " ", xml)
                    xml = re.sub(r"\\s+", " ", xml)
                    return xml.strip()

                f.write("\n=== footnotes (xml text) ===\n")
                if foot.strip():
                    f.write(xml_to_text(foot) + "\n")
                else:
                    f.write("(empty)\n")

                f.write("\n=== endnotes (xml text) ===\n")
                if end.strip():
                    f.write(xml_to_text(end) + "\n")
                else:
                    f.write("(empty)\n")
            except Exception as _e:
                f.write("\n=== footnotes/endnotes ===\n")
                f.write(f"(failed) {_e}\n")

        print("dump_converted_txt:", str(dump_path))
        print("export_dir:", str(export_dir))
    except Exception as e:
        print("dump_converted_txt: (failed)", str(e))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())


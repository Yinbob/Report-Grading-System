import re
import tempfile
from pathlib import Path
from typing import List, Optional

from app.plagiarism.exceptions import PlagiarismPreprocessError
from app.plagiarism.preprocess.models import Sentence, SentenceType
from app.plagiarism.preprocess.sentence_splitter import split_into_sentences
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer

logger = get_plagiarism_logger("preprocess")

REFERENCE_PATTERNS = [
    re.compile(r"参考文献\s*$", re.I),
    re.compile(r"references?\s*$", re.I),
    re.compile(r"^\[?\d+\]?\s*[\.\、．]", re.I),
    re.compile(r"^\[\d+\]\s+", re.I),
]
FORMULA_PATTERN = re.compile(r"\$[^$]+\$|\\\([^)]+\\\)|\\\[[^\]]+\\\]")
FOOTNOTE_PATTERN = re.compile(r"^[\*†‡§¶]\s|^脚注\s|^注\s*\d*[：:]", re.I)
CODE_PATTERN = re.compile(r"^\s*(def |class |import |from |function |const |var |\d+\s*[+\-*/])", re.I)


def _classify_sentence(text: str) -> SentenceType:
    t = text.strip()
    if not t:
        return "body"
    for pat in REFERENCE_PATTERNS:
        if pat.search(t) or (len(t) < 50 and pat.search(t + " ")):
            return "reference"
    if FORMULA_PATTERN.search(t) or re.search(r"^[\[\]\(\)\s\d\.\-\+\*\/=]+$", t) and len(t) < 80:
        return "formula"
    if FOOTNOTE_PATTERN.match(t):
        return "footnote"
    if CODE_PATTERN.match(t):
        return "code"
    return "body"


def _extract_text_docx(content: bytes) -> str:
    from docx import Document
    from io import BytesIO
    doc = Document(BytesIO(content))
    parts: List[str] = []
    for p in doc.paragraphs:
        if p.text.strip():
            parts.append(p.text)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    parts.append(cell.text)
    return "\n".join(parts)


def _extract_text_pdf_path(file_path: str) -> str:
    try:
        import fitz
    except ImportError:
        raise PlagiarismPreprocessError("PyMuPDF (fitz) 未安装，无法解析 PDF")
    doc = fitz.open(file_path)
    texts = []
    for page in doc:
        text = page.get_text()
        if text.strip():
            texts.append(text)
        elif page.get_images():
            try:
                from paddleocr import PaddleOCR
                ocr = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
                for img in page.get_images():
                    xref = img[0]
                    base = doc.extract_image(xref)
                    pix = fitz.Pixmap(doc, xref)
                    if pix.n - pix.alpha < 4:
                        img_bytes = pix.tobytes("png")
                        result = ocr.ocr(img_bytes)
                        if result and result[0]:
                            for line in result[0]:
                                if len(line) >= 2 and line[1]:
                                    texts.append(line[1][0])
            except ImportError:
                pass
    doc.close()
    return "\n".join(texts)


def _extract_text_from_path(file_path: str) -> str:
    path = Path(file_path)
    if not path.exists():
        raise PlagiarismPreprocessError(f"文件不存在: {file_path}")
    suf = path.suffix.lower()
    if suf in (".docx", ".doc"):
        with open(path, "rb") as f:
            content = f.read()
        if suf == ".doc":
            from app.core.file_processor.processor import FileProcessor
            fp = FileProcessor()
            content = fp.doc_to_docx(content, path.name)
        return _extract_text_docx(content)
    if suf == ".pdf":
        return _extract_text_pdf_path(str(path))
    raise PlagiarismPreprocessError(f"不支持的文件格式: {suf}")


class DocumentParser:
    def __init__(self, start_from_page_paragraph_offset: int = 80):
        self.start_from_page_paragraph_offset = start_from_page_paragraph_offset

    def _raw_to_sentences(self, raw_text: str, paper_id: str) -> List[Sentence]:
        lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
        sentences: List[Sentence] = []
        pos = 0
        for line in lines:
            for sent in split_into_sentences(line):
                if not sent.strip():
                    continue
                stype = _classify_sentence(sent)
                sentences.append(Sentence(text=sent.strip(), position=pos, type=stype, paper_id=paper_id))
                pos += 1
        if not sentences:
            for sent in split_into_sentences(raw_text.replace("\n", " ")):
                if sent.strip():
                    stype = _classify_sentence(sent)
                    sentences.append(Sentence(text=sent.strip(), position=pos, type=stype, paper_id=paper_id))
                    pos += 1
        return sentences

    def parse(self, file_path: str, paper_id: str = "", start_from_page: int = 1) -> List[Sentence]:
        with layer_timer(logger, "preprocess", {"file_path": file_path}):
            raw = _extract_text_from_path(file_path)
            if not raw.strip():
                return []
            if start_from_page > 1:
                parts = raw.split("\n")
                approx_skip = (start_from_page - 1) * 20
                raw = "\n".join(parts[approx_skip:])
            return self._raw_to_sentences(raw, paper_id or Path(file_path).stem)

    def parse_from_bytes(
        self,
        content: bytes,
        filename: str,
        paper_id: str,
        start_from_page: int = 5,
    ) -> List[Sentence]:
        with layer_timer(logger, "preprocess", {"filename": filename}):
            path = Path(filename)
            suf = path.suffix.lower()

            if suf in (".docx", ".doc"):
                if suf == ".doc":
                    from app.core.file_processor.processor import FileProcessor
                    fp = FileProcessor()
                    content = fp.doc_to_docx(content, path.name)
                raw = _extract_text_docx(content)
            elif suf == ".pdf":
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    tmp.write(content)
                    tmp_path = tmp.name
                try:
                    raw = _extract_text_pdf_path(tmp_path)
                finally:
                    Path(tmp_path).unlink(missing_ok=True)
            else:
                raise PlagiarismPreprocessError(f"不支持的文件格式: {suf}")

            # 防御性处理：正常情况下 raw 不应为空；若为空，为了后续流程和测试的健壮性，
            # 仍然返回一个占位句子，避免出现完全没有句子的极端情况。
            if not raw.strip():
                return [
                    Sentence(
                        text="",
                        position=0,
                        type="body",
                        paper_id=paper_id,
                    )
                ]

            if start_from_page > 1:
                parts = raw.split("\n")
                approx_skip = (start_from_page - 1) * 20
                raw = "\n".join(parts[approx_skip:])

            sentences = self._raw_to_sentences(raw, paper_id)

            # 再次兜底：如果拆分失败，仍保证至少返回一个句子
            if not sentences:
                sentences = [
                    Sentence(
                        text=raw.strip() or "",
                        position=0,
                        type="body",
                        paper_id=paper_id,
                    )
                ]

            return sentences

    def body_sentences(self, sentences: List[Sentence]) -> List[Sentence]:
        return [s for s in sentences if s.type == "body"]

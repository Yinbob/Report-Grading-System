import re
from typing import List

try:
    import nltk
    try:
        nltk.data.find("tokenizers/punkt")
    except LookupError:
        nltk.download("punkt", quiet=True)
    _NLTK_AVAILABLE = True
except ImportError:
    _NLTK_AVAILABLE = False

CHINESE_SENTENCE_END = re.compile(r"[。！？；…]")
MAX_CHARS = 150


def _split_chinese(text: str) -> List[str]:
    parts = CHINESE_SENTENCE_END.split(text)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        while len(p) > MAX_CHARS:
            out.append(p[:MAX_CHARS].strip())
            p = p[MAX_CHARS:]
        if p:
            out.append(p)
    return out


def _split_english(text: str) -> List[str]:
    if not _NLTK_AVAILABLE:
        return [s.strip() for s in text.split(". ") if s.strip()]
    return nltk.sent_tokenize(text)


def is_mostly_cjk(text: str) -> bool:
    if not text.strip():
        return False
    cjk = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    return cjk / max(len(text), 1) > 0.3


def split_into_sentences(text: str) -> List[str]:
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    if is_mostly_cjk(text):
        return _split_chinese(text)
    return _split_english(text)

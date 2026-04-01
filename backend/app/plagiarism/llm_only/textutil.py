import re
from typing import Tuple


def truncate_to_sentences(text: str, max_chars: int) -> Tuple[str, bool]:
    """
    按句末标点尽量在完整句边界截断，不超过 max_chars。
    返回 (截断后文本, 是否发生过截断)。
    """
    if not text:
        return "", False
    if max_chars <= 0:
        return "", True
    if len(text) <= max_chars:
        return text, False

    parts = re.split(r"(?<=[。！？.!?])\s*", text)
    if len(parts) == 1 or (len(parts) == 2 and not parts[-1]):
        cut = text[:max_chars].rstrip()
        return cut, len(cut) < len(text)

    buf = ""
    for seg in parts:
        if not seg:
            continue
        if len(buf) + len(seg) > max_chars:
            break
        buf += seg
    if buf.strip():
        return buf.strip(), len(buf) < len(text)
    cut = text[:max_chars].rstrip()
    return cut, True

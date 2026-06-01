"""
通用文本工具：供 Function Calling 等场景调用的纯函数。
"""
import json
import re
from typing import Any, Dict, List, Optional


def count_characters(text: str) -> int:
    """精确统计字符数（Unicode 码位），等价于 len(text)。"""
    return len(text)


_RE_YEAR_HEAD = re.compile(r"^(?:19|20)\d{2}\s*[年年:：\-—．.]\s*")
_RE_MD_SEP_ROW = re.compile(r"^\|.+\|$")


def _is_noise_or_sep_line(stripped: str) -> bool:
    if not stripped:
        return False
    if _RE_MD_SEP_ROW.match(stripped) and "---" in stripped:
        return True
    if re.match(r"^[\-:=\s_|]+$", stripped):
        return True
    return False


def _is_heading_only(stripped: str) -> bool:
    if len(stripped) > 24:
        return False
    return stripped in (
        "参考文献",
        "参考文献列表",
        "References",
        "REFERENCE",
        "主要参考文献",
    )


def _is_reference_entry_start(line: str) -> bool:
    s = line.lstrip()
    if not s or s.startswith("|"):
        return False
    if _is_heading_only(s):
        return False
    if _RE_YEAR_HEAD.match(s):
        return False
    if s.startswith("["):
        return bool(re.match(r"^\[\d+\]", s))
    if re.match(r"^\d{1,3}[\.\)、．]", s):
        return True
    if re.match(r"^\(\d{1,3}\)", s):
        return True
    if re.match(r"^[（(]\d{1,3}[）)]", s):
        return True
    if re.match(r"^\d{1,2}\s+[A-Za-z\u4e00-\u9fff]", s):
        return True
    # 无显式编号前缀：交叉引用/域导致编号缺失时，按典型著录线索兜底
    if re.search(
        r"\[EB/OL\]|\[J\]|\[M\]|\[C\]|\[D\]|\[R\]|\[S\]|\[N\]|"
        r"doi\s*:|DOI:|doi\.org|https?://|ISBN|ISSN|"
        r"Journal|Proceedings|Conference|Press|Springer|Elsevier|IEEE|ACM|"
        r"IACR|TCHES|Cryptogr\.|EuroSP|\bTransactions\b|"
        r"《[^》]{2,}》",
        s,
        re.I,
    ):
        return True
    # 与续行合并的「强起行」一致：无 [J]/IEEE 等弱线索时仍可能是一条有效著录（如仅含 AFRICACRYPT 等）
    if _is_strong_new_reference_line(s):
        return True
    return False


def _is_strong_new_reference_line(line: str) -> bool:
    """
    判断本行是否像「一条新文献」的起始行（用于合并续行：非强起行则并入上一条）。
    与 _is_reference_entry_start 的「弱线索」（行内任意位置 IEEE 等）区分开，避免续行被算成新条目。
    """
    s = line.lstrip()
    if not s:
        return False
    if s.startswith("|"):
        return s.count("|") >= 2
    if _is_heading_only(s):
        return False
    if _RE_YEAR_HEAD.match(s):
        return False
    if s.startswith("[") and re.match(r"^\[\d+\]", s):
        return True
    if re.match(r"^\d{1,3}[\.\)、．]", s):
        return True
    if re.match(r"^\(\d{1,3}\)", s) or re.match(r"^[（(]\d{1,3}[）)]", s):
        return True
    if re.match(r"^\d{1,3}\s+[A-Za-z\u4e00-\u9fff]", s):
        return True
    # 英文著者行：姓, …（含 Botros,L., 等紧凑写法）
    if re.match(r"^[A-Z][a-zA-Z0-9''\-\s]{0,40},\s*", s):
        return True
    # 中文：作者，… 或 作者。篇名…
    if re.match(r"^[\u4e00-\u9fff]{2,12}[,，、]\s*[\u4e00-\u9fff]", s):
        return True
    if re.match(r"^[\u4e00-\u9fff]{1,6}[。．]\s*[\u4e00-\u9fff]", s):
        return True
    return False


def _merge_reference_continuation_lines(lines: List[str]) -> List[str]:
    """将换行折行的同一条文献合并为单行，再计数。"""
    out: List[str] = []
    for st in lines:
        if not out:
            out.append(st)
            continue
        if _is_strong_new_reference_line(st):
            out.append(st)
        else:
            out[-1] = f"{out[-1]} {st}".strip()
    return out


def _try_markdown_reference_table(text: str) -> Optional[int]:
    lines = [ln.rstrip() for ln in text.strip().split("\n") if ln.strip()]
    if len(lines) < 3:
        return None
    if not lines[0].lstrip().startswith("|"):
        return None
    if len(lines) < 2 or "---" not in lines[1]:
        return None
    header = lines[0]
    if not any(k in header for k in ("序号", "作者", "文献", "题目", "书名", "刊名", "论文")):
        return None
    cnt = 0
    for ln in lines[2:]:
        st = ln.strip()
        if not st.startswith("|") or "---" in st:
            continue
        cells = [c.strip() for c in st.strip("|").split("|")]
        cells = [c for c in cells if c]
        if len(cells) < 2:
            continue
        body = "".join(cells)
        if len(body) < 4:
            continue
        cnt += 1
    return cnt if cnt > 0 else None


def _fallback_non_numbered(text: str) -> int:
    s = text.strip()
    blocks = [b.strip() for b in re.split(r"\n(?:\s*\n)+", s) if b.strip()]
    if len(blocks) >= 2:
        return len(blocks)
    lines: List[str] = []
    for ln in s.split("\n"):
        st = ln.strip()
        if not st:
            continue
        if _is_noise_or_sep_line(st):
            continue
        if _is_heading_only(st):
            continue
        lines.append(st)
    if not lines:
        return 0
    if len(lines) == 1:
        return 1
    lines = _merge_reference_continuation_lines(lines)
    if len(lines) == 1:
        return 1
    avg = sum(len(x) for x in lines) / len(lines)
    if avg >= 28:
        return len(lines)
    return max(1, len(blocks) if blocks else 1)


def count_reference_entries(text: str) -> int:
    """
    启发式统计参考文献条目数（不调用外部库）。
    优先：Markdown 参考文献表（| 序号 | … |）数据行；
    其次：行首编号 [n]/n./n）/（n）及「数字 + 作者」起行；
    否则：空行分段；再否则按非空行（中长行）计数。
    """
    if text is None:
        return 0
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = raw.strip()
    if not s:
        return 0

    tbl = _try_markdown_reference_table(raw)
    if tbl is not None:
        return tbl

    lines_in: List[str] = []
    for ln in raw.split("\n"):
        st = ln.strip()
        if not st:
            continue
        if _is_noise_or_sep_line(st):
            continue
        if _is_heading_only(st):
            continue
        lines_in.append(st)

    merged = _merge_reference_continuation_lines(lines_in)
    numbered = sum(1 for m in merged if _is_reference_entry_start(m))

    if numbered > 0:
        return numbered

    return _fallback_non_numbered(raw)


# OpenAI / DeepSeek 兼容的 tools 定义（type + function）
COUNT_CHARACTERS_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "count_characters",
        "description": (
            "统计一段文字的 Unicode 字符数（与 len 一致），返回 character_count。"
            "可用于批改中核对本章或某片段是否达到字数类评分标准。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "待统计正文；批改场景可省略，由服务端按当前章节处理。",
                },
            },
            "required": ["text"],
        },
    },
}


COUNT_REFERENCE_ENTRIES_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "count_reference_entries",
        "description": (
            "对参考文献列表、表格型文献表等做确定性条目计数，返回 reference_entry_count。"
            "适用于「不少于 N 篇」「条目是否够」等与条数相关的评分核验。"
            "独立对话须在 text 中传全文；批改时可省略 text，由服务端按当前章节正文统计。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "待统计的文献列表全文；独立对话必填；批改可省略。",
                },
            },
        },
    },
}


DEFAULT_TOOLS_CHAT_TOOLS: list = [COUNT_CHARACTERS_TOOL, COUNT_REFERENCE_ENTRIES_TOOL]


def execute_registered_tool(name: str, arguments_json: str) -> str:
    """
    根据工具名执行内置实现，返回写入 role=tool 的 content 字符串（建议为 JSON）。
    未注册的工具返回 error 字段，便于模型自行纠正。
    """
    try:
        args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError:
        args = {}
    if name == "count_characters":
        raw = args.get("text", "")
        text = raw if isinstance(raw, str) else (str(raw) if raw is not None else "")
        n = count_characters(text)
        return json.dumps({"character_count": n}, ensure_ascii=False)
    if name == "count_reference_entries":
        raw = args.get("text", "")
        text = raw if isinstance(raw, str) else (str(raw) if raw is not None else "")
        if not text.strip():
            return json.dumps(
                {"error": "请在参数 text 中传入待统计的参考文献全文"},
                ensure_ascii=False,
            )
        n = count_reference_entries(text)
        return json.dumps({"reference_entry_count": n}, ensure_ascii=False)
    return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)

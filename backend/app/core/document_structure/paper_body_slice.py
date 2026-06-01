"""
课程论文模板：基于「报告题名」和「评阅人签字」字段的位置确定正文段落范围。
structure_converter 仅依赖本模块的锚点结果；失败时回退为全文段落。
"""
from __future__ import annotations

import os
import re
from typing import Dict, List, Optional, Tuple

from docx import Document
from docx.document import Document as DocumentObject
from docx.oxml.ns import qn
from docx.table import Table

from app.utils.logger import get_logger

logger = get_logger("paper_body_slice")

# 连续若干段不像参考文献条目则结束；略放宽以减少误截断学生【1】/换行体例
_REF_NON_ENTRY_BAD_STREAK = 5

# 参考文献段之后常见模板标题（遇到则停止，该段不包含在正文内）
_TEMPLATE_TRAILER_MARKERS: Tuple[str, ...] = (
    "阅卷记录表",
    "成绩评定",
    "论文（作业）基本内容",
    "写作格式要求",
    "课程考核",
    "成绩评定指标和评分",
    "论文必须严格按照以下的章节",
    "章节内容及顺序撰写",
    "本文件装订在上交材料",
    "电子版发到",
    "（邮件标题：",
    "（文件名：",
)

# 开头常见模板提示，用于识别前置规则说明而非正文起点
_TEMPLATE_LEADING_MARKERS: Tuple[str, ...] = (
    "评阅人签字",
    "模板 专业术语列表",
    "论文（作业）题目",
    "写作格式要求",
    "成绩评定指标和评分",
    "阅卷记录表",
    "本文件装订在上交材料",
    "电子版发到",
)

# 参考文献标题行：含关键词且不宜过长（避免正文句子误匹配）
_REF_HEADING_MAX_LEN = 100


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip())


_TERM_LIST_NUM_PREFIX = re.compile(r"^(\d+[\.．、]\s*)+")
_TERM_LIST_CN_ENUM_PREFIX = re.compile(r"^([一二三四五六七八九十百千]+[、.．]\s*)+")
_TERM_LIST_PAREN_NUM_PREFIX = re.compile(r"^[(（]\d+[）)]\s*")


def paragraph_contains_term_list_heading(text: str) -> bool:
    """段落是否视为「专业术语列表」标题（允许前导编号如 1. / 一、）。"""
    raw = (text or "").strip()
    if not raw:
        return False
    t = _normalize_ws(raw)
    for _ in range(8):
        m = _TERM_LIST_NUM_PREFIX.match(t)
        if m:
            t = t[m.end() :]
            continue
        m = _TERM_LIST_CN_ENUM_PREFIX.match(t)
        if m:
            t = t[m.end() :]
            continue
        m = _TERM_LIST_PAREN_NUM_PREFIX.match(t)
        if m:
            t = t[m.end() :]
            continue
        break
    return "专业术语列表" in t


def paragraph_is_references_heading(text: str) -> bool:
    """段落是否视为「参考文献」章节标题（非条目行）。"""
    raw = (text or "").strip()
    if not raw or len(raw) > _REF_HEADING_MAX_LEN:
        return False
    if "参考文献" not in _normalize_ws(raw):
        return False
    if looks_like_reference_line(raw):
        return False
    return True


def looks_like_reference_line(text: str) -> bool:
    """
    粗略识别参考文献条目行：前导编号 + 常见类型/载体线索。
    兼容 [1] / 【1】 / 1. / 1、 及英文卷期、DOI、URL 等。
    """
    s = (text or "").strip()
    if len(s) < 4:
        return False
    head = re.match(
        r"^\s*(\[\d+\]|【\d+】|［\d+］|\d{1,3}[\.．、]\s*|\d{1,3}[)）]\s*|\(\d+\)\s*)",
        s,
    )
    if not head:
        return False
    # 课程模板常见：正文引用【1】，参考文献表亦用【1】起行且较长
    if len(s) >= 16 and re.match(r"^\s*【\d+】", s):
        return True
    if len(s) >= 16 and re.match(r"^\s*\[\d+\]", s):
        return True
    if len(s) < 8:
        return False
    markers = (
        r"\[[A-Z]{1,4}/[A-Z]{1,12}\]|\[[MJCD]\]|【[MJCD]】|"
        r"\[EB/OL\]|\[J\]|\[M\]|\[C\]|\[D\]|"
        r"专著|期刊|学位论文|硕士论文|博士论文|报纸|会议论文|"
        r"Journal|Proceedings|Conference|Press|ISBN|ISSN|"
        r"doi\s*:|DOI:|https?://|Vol\.|NO\.|pp\.|第.+卷|第.+期|"
        r"《[^》]{2,}》"
    )
    return bool(re.search(markers, s, re.I))


def looks_like_reference_line_no_prefix(text: str) -> bool:
    """
    识别“无显式编号前缀”的参考文献条目行。
    场景：Word 中参考文献序号使用交叉引用/域，导出或 python-docx 读取时编号可能缺失，
    但条目本体（作者/题名/载体类型/年份/DOI/URL 等）仍在。
    """
    s = (text or "").strip()
    if len(s) < 12:
        return False
    # 排除标题行（避免把“参考文献”当条目）
    if paragraph_is_references_heading(s):
        return False

    # 强信号：常见著录类型/载体、URL/DOI、ISBN/ISSN、书名号等
    markers = (
        r"\[[A-Z]{1,4}/[A-Z]{1,12}\]|\[[MJCD]\]|【[MJCD]】|"
        r"\[EB/OL\]|\[J\]|\[M\]|\[C\]|\[D\]|\[R\]|\[S\]|\[N\]|"
        r"专著|期刊|学位论文|硕士论文|博士论文|报纸|会议论文|出版社|"
        r"Journal|Proceedings|Conference|Press|Springer|Elsevier|IEEE|ACM|"
        r"doi\s*:|DOI:|doi\.org|https?://|ISBN|ISSN|"
        r"Vol\.|NO\.|pp\.|第.+卷|第.+期|"
        r"《[^》]{2,}》"
    )
    if re.search(markers, s, re.I):
        return True

    # 次强信号：出现年份 + 若干标点/结构，常见于“作者. 题名. 刊名, 年份.”体例
    if re.search(r"\b(19|20)\d{2}\b", s):
        punct = sum(1 for ch in s if ch in ".:,;，。；：/()（）[]【】")
        if punct >= 2 and len(s) >= 18:
            return True

    return False


def looks_like_bibliography_line_loose(text: str) -> bool:
    """
    识别无【1】/[1] 前缀的英文著录行（作者, et al. 题名[C]//… 年份 等）。
    与 looks_like_reference_line 互补，避免参考文献表被整体裁掉。
    """
    s = (text or "").strip()
    if len(s) < 35:
        return False
    if not re.search(r"\b(19|20)\d{2}\b", s):
        return False
    return bool(
        re.search(
            r"et\s*al\.?|et\s+al\b|Proceedings|Conference|Symposium|Workshop|"
            r"NeurIPS|EMNLP|ICLR|ICML|ACL|CVPR|OSDI|USENIX|IEEE|ACM|Springer|"
            r"arXiv|doi\.org|DOI:|https?://|ISBN|"
            r"\[[CMJDEV]/|//",
            s,
            re.I,
        )
    )


def _table_second_row_first_col_nonempty(table: Table) -> bool:
    rows = table.rows
    if len(rows) < 2:
        return False
    try:
        c0 = rows[1].cells[0]
        inner = " ".join(
            p.text for p in c0.paragraphs if (p.text or "").strip()
        )
        inner = re.sub(r"\s+", "", inner)
        return bool(inner)
    except (IndexError, ValueError):
        return False


def _para_element_to_index(doc: DocumentObject) -> Dict:
    return {para._element: idx for idx, para in enumerate(doc.paragraphs)}


def first_table_after_paragraph(doc: DocumentObject, para_idx: int) -> Optional[Table]:
    """文档顺序上，位于指定段落后的第一个表格。"""
    para_el_to_idx = _para_element_to_index(doc)
    seen_target = False
    tbl_idx = -1
    for child in doc.element.body.iterchildren():
        tag = getattr(child, "tag", "")
        if tag.endswith("}p"):
            idx = para_el_to_idx.get(child)
            if idx == para_idx:
                seen_target = True
        elif tag.endswith("}tbl"):
            tbl_idx += 1
            if seen_target and tbl_idx < len(doc.tables):
                return doc.tables[tbl_idx]
    return None


def _collect_term_list_paragraph_indices(doc: DocumentObject) -> List[int]:
    return [
        i
        for i, para in enumerate(doc.paragraphs)
        if paragraph_contains_term_list_heading(para.text)
    ]


def _is_probably_template_section_heading(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if "模板" in raw:
        return True
    for marker in _TEMPLATE_LEADING_MARKERS:
        if marker in raw:
            return True
    return False


def _candidate_likely_followed_by_later_template_section(
    doc: DocumentObject, candidate_idx: int, scan_end_idx: int, max_scan: int = 8
) -> bool:
    stop_idx = min(len(doc.paragraphs), candidate_idx + 1 + max_scan, scan_end_idx)
    for idx in range(candidate_idx + 1, stop_idx):
        raw = (doc.paragraphs[idx].text or "").strip()
        if not raw:
            continue
        if _is_probably_template_section_heading(raw):
            return True
    return False


def _find_body_start_in_no_term_list_document(doc: DocumentObject) -> Optional[int]:
    ref_candidates = _collect_reference_heading_indices(doc)
    if not ref_candidates:
        return None
    first_ref_idx = ref_candidates[0]
    for idx, para in enumerate(doc.paragraphs):
        if idx >= first_ref_idx:
            break
        text = (para.text or "").strip()
        if not text:
            continue
        if _is_probably_template_section_heading(text):
            continue
        if len(text) < 10 and not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", text):
            continue
        return idx
    return None


def _pick_body_start_paragraph_index(doc: DocumentObject) -> Optional[int]:
    """
    从后往前寻找「专业术语列表」起点：优先选择最后一个真正带正文表格的候选，
    避免先出现的模板说明段被误判；若无候选则回退到首个非模板正文段。
    """
    candidates = _collect_term_list_paragraph_indices(doc)
    if not candidates:
        fallback = _find_body_start_in_no_term_list_document(doc)
        if fallback is not None:
            logger.info(
                "未找到专业术语列表，回退到首个非模板正文段落 %s",
                fallback,
            )
            return fallback
        logger.warning("未找到包含「专业术语列表」的段落，无法用语义锚点裁切正文")
        return None

    ref_candidates = _collect_reference_heading_indices(doc)
    first_ref_idx = ref_candidates[0] if ref_candidates else len(doc.paragraphs)

    for idx in reversed(candidates):
        if idx >= first_ref_idx:
            logger.info(
                "跳过出现在参考文献后的专业术语列表候选段落 %s",
                idx,
            )
            continue

        if _is_probably_template_section_heading(doc.paragraphs[idx].text):
            logger.info(
                "跳过疑似模板区专业术语列表候选段落 %s",
                idx,
            )
            continue

        tbl = first_table_after_paragraph(doc, idx)
        if tbl is not None and _table_second_row_first_col_nonempty(tbl):
            if _candidate_likely_followed_by_later_template_section(
                doc, idx, first_ref_idx
            ):
                logger.info(
                    "跳过后续出现模板标记的候选段落 %s",
                    idx,
                )
                continue
            logger.info(
                "正文起点：段落 %s（专业术语列表 + 后续非空表）",
                idx,
            )
            return idx

    fallback = candidates[-1]
    logger.warning(
        "未找到「专业术语列表」后接非空表，回退到最后一个候选段落 %s",
        fallback,
    )
    return fallback


def _collect_reference_heading_indices(doc: DocumentObject) -> List[int]:
    return [
        i
        for i, para in enumerate(doc.paragraphs)
        if paragraph_is_references_heading(para.text)
    ]


def _normalize_title_text(text: str) -> str:
    return re.sub(r'[：:、，,。.（）()【】\[\]《》\s]+', '', (text or '').strip()).lower()


def _paragraph_matches_report_title(text: str, report_title: str) -> bool:
    normalized_text = _normalize_title_text(text)
    normalized_title = _normalize_title_text(report_title)
    if not normalized_text or not normalized_title:
        return False
    # 题名强匹配：
    # - 纯题名行：段落文本（规范化后）与题名（规范化后）完全一致
    # - 标签 + 题名：如「报告题名：xxx」「题目：xxx」「论文（作业）题目：xxx」等，
    #   仅取分隔符后的题名本体参与完全一致匹配
    # 避免正文句子包含部分关键词时误匹配成题名，从而把正文范围截断到文末小段。
    if normalized_text == normalized_title:
        return True

    raw = (text or "").strip()
    if not raw:
        return False

    # 常见的题名标签（只用于“标签+题名”强匹配，不做模糊包含）
    label_patterns = (
        r"报告题名",
        r"论文.*题目",
        r"论文（作业）题目",
        r"论文\(作业\)题目",
        r"题目",
        r"标题",
    )
    if re.search(rf"(?:{'|'.join(label_patterns)})\s*[：:]", raw, flags=re.I):
        parts = re.split(r"[：:]", raw, 1)
        if len(parts) == 2:
            tail = parts[1].strip()
            if _normalize_title_text(tail) == normalized_title:
                return True

    return False


def _find_title_paragraph_index(
    doc: DocumentObject,
    report_title: Optional[str] = None,
) -> Optional[int]:
    """查找包含「报告题名」或文档中实际题目的段落索引。"""
    if report_title:
        # 题名通常位于文档靠前位置；只在前若干段内强匹配，避免正文句误判为题名
        max_scan = min(len(doc.paragraphs), 120)
        for i, para in enumerate(doc.paragraphs[:max_scan]):
            text = (para.text or "").strip()
            if not text:
                continue
            # 题名行一般较短；过长段落更可能是正文句子
            if len(text) > 80:
                continue
            if _paragraph_matches_report_title(text, report_title):
                logger.info(
                    "根据文件名题目匹配到文档标题段落 %s: %s",
                    i,
                    text[:50],
                )
                return i

    title_label_patterns = [
        re.compile(r"报告题名", re.I),
        re.compile(r"论文.*题目", re.I),
        re.compile(r"题目.*[:：]", re.I),
        re.compile(r"标题.*[:：]", re.I),
    ]

    def _looks_like_format_instruction(text: str) -> bool:
        if not text:
            return False
        if re.search(r"^正文(?:$|[：:，,；;])", text):
            return True
        if re.search(r"用\d+号", text):
            return True
        if len(text) <= 40 and re.search(r"宋体|加粗|居中|字号|字体|格式|要求|黑体|楷体", text):
            return True
        return False

    for i, para in enumerate(doc.paragraphs):
        text = (para.text or "").strip()
        if not text:
            continue

        is_title_label = False
        for pattern in title_label_patterns:
            if pattern.search(text):
                is_title_label = True
                break

        if is_title_label:
            # 「报告题名：具体题目」「题目：xxx」等同段含题目时，本段即题目行（正文从下一段起）
            if re.search(r"[：:]", text):
                _parts = re.split(r"[：:]", text, 1)
                if len(_parts) > 1:
                    _tail = _parts[1].strip()
                    if len(_tail) > 1 and not _looks_like_format_instruction(_tail):
                        logger.info("题名与标签同段，题目行 %s: %s", i, text[:50])
                        return i
            logger.info("找到报告题名标签段落 %s: %s", i, text[:50])
            for j in range(i + 1, min(i + 5, len(doc.paragraphs))):
                next_text = (doc.paragraphs[j].text or "").strip()
                if not next_text:
                    continue
                if _looks_like_format_instruction(next_text):
                    continue
                if len(next_text) > 3:
                    logger.info("找到实际报告题目段落 %s: %s", j, next_text[:50])
                    return j
            if i + 1 < len(doc.paragraphs):
                next_text = (doc.paragraphs[i + 1].text or "").strip()
                if next_text:
                    logger.info("使用题名标签后的段落 %s: %s", i + 1, next_text[:50])
                    return i + 1

    return None


def _find_reviewer_signature_paragraph_index(doc: DocumentObject) -> Optional[int]:
    """查找包含「评阅人签字」的段落索引。"""
    signature_patterns = [
        re.compile(r"评阅人签字", re.I),
        re.compile(r"评阅人.*签字", re.I),
        re.compile(r"教师签字", re.I),
        re.compile(r"指导教师.*签字", re.I),
    ]
    
    for i, para in enumerate(doc.paragraphs):
        text = (para.text or "").strip()
        if not text:
            continue
        for pattern in signature_patterns:
            if pattern.search(text):
                logger.info("找到评阅人签字段落 %s: %s", i, text[:50])
                return i
    return None


def _signature_relatively_forward_in_document(
    signature_idx: int, total_paragraphs: int
) -> bool:
    """评阅人签字段落在全文是否相对靠前（段落索引落在文档前半）。"""
    if total_paragraphs <= 0:
        return True
    return signature_idx * 2 < total_paragraphs


def _determine_body_bounds_by_title_and_signature(
    doc: DocumentObject,
    report_title: Optional[str] = None,
) -> Optional[Tuple[int, int]]:
    """
    先根据「评阅人签字」在全文的前/后半位置判断，再结合与题名的段落先后定界。

    有题名且有签字时（正文含题目段本身）：
    - 若签字段先于题名段：正文为题名段起至文末。
    - 否则题名先于签字：若签字仍在全文前半 → 正文为题名段起至文末；若签字在全文后半 → 正文为题名段起至签字段之前。

    另有：无签字仅题名则从题名段起至文末；无题名仅有签字（按签字在文档前半/后半分支）；二者皆无则全文。
    """
    title_idx = _find_title_paragraph_index(doc, report_title=report_title)
    signature_idx = _find_reviewer_signature_paragraph_index(doc)
    
    total_paragraphs = len(doc.paragraphs)
    
    if title_idx is None and signature_idx is None:
        # 两个都没有，整个文档都是正文
        logger.info("未找到题名和签字，整个文档作为正文")
        return 0, total_paragraphs - 1
    
    if signature_idx is None:
        # 没有签字，有题名，从题名段起至文末（含题目）
        logger.info("有题名无签字，从题名段到结尾作为正文")
        return title_idx, total_paragraphs - 1
    
    if title_idx is None:
        if signature_idx < total_paragraphs // 2:
            logger.info("签字在前边，从签字之后到结尾作为正文")
            return signature_idx + 1, total_paragraphs - 1
        logger.info("无题名但签字在后边，从开头到签字前作为正文")
        return 0, signature_idx - 1

    # 以下：题名与签字均存在
    assert title_idx is not None and signature_idx is not None

    if signature_idx < title_idx:
        # 段落序上签字在题名之前（封面表常见，即使索引已过半篇仍以题名起算至末）
        logger.info(
            "评阅人签字在题名之前（题名在签字之后），正文为题名段起至文末"
        )
        return title_idx, total_paragraphs - 1

    # 题名先于签字（段落序）
    if not (title_idx < signature_idx):
        logger.warning(
            "题名与签字索引异常: title=%s signature=%s",
            title_idx,
            signature_idx,
        )
        return None

    sig_forward = _signature_relatively_forward_in_document(
        signature_idx, total_paragraphs
    )
    if sig_forward:
        # 全文前半 + 签字在题名之后（段落序）→ 题名段起至文末
        logger.info(
            "评阅人签字在全文相对靠前且在题名之后，正文为题名段起至文末"
        )
        return title_idx, total_paragraphs - 1

    logger.info(
        "评阅人签字在全文相对靠后，正文为题名段起至签字段之前"
    )
    start_body = title_idx
    end_body = signature_idx - 1
    if start_body > end_body:
        logger.warning("题名段与签字段之间无正文段落")
        return None
    return start_body, end_body


def _find_end_paragraph_inclusive(
    doc: DocumentObject, ref_start_idx: int, body_start_idx: int
) -> int:
    """
    从「参考文献」标题段起向后扫描 body 顺序，直到模板关键词或文档结束。
    参考文献标题后的内容（不论是否带编号/是否能被启发式识别为条目）均视为参考文献区域的一部分并保留。
    """
    para_el_to_idx = _para_element_to_index(doc)
    collecting = False
    last_good = ref_start_idx

    for child in doc.element.body.iterchildren():
        tag = getattr(child, "tag", "")
        if tag.endswith("}tbl"):
            # 参考文献后常见“表格型文献表”；不因为表格而截断参考文献区域
            continue

        if not tag.endswith("}p"):
            continue

        pid = para_el_to_idx.get(child)
        if pid is None:
            continue

        if pid < ref_start_idx:
            continue

        if pid == ref_start_idx:
            collecting = True
            last_good = ref_start_idx
            continue

        if not collecting:
            continue

        raw = (doc.paragraphs[pid].text or "").replace("\u00a0", " ")
        text = re.sub(r"[ \t]+", " ", raw).strip()

        if any(m in text for m in _TEMPLATE_TRAILER_MARKERS):
            logger.info(
                "遇到模板关键词段落 %s，参考文献结束于段落 %s",
                pid,
                last_good,
            )
            break

        if not text:
            continue

        # 只要在「参考文献」标题之后出现了非空段落，就纳入参考文献区域（直到模板尾部关键词）
        last_good = pid

    if last_good < body_start_idx:
        last_good = max(last_good, ref_start_idx)
    return last_good


def find_paper_body_paragraph_bounds(
    doc: DocumentObject,
    report_title: Optional[str] = None,
) -> Optional[Tuple[int, int]]:
    """
    基于报告题名和评阅人签字的位置确定正文范围。
    
    逻辑：正文含题目段；见 _determine（先判签字在全文前/后半，再与题名段落序组合）。
    
    返回 (start_para_idx, end_para_idx)，均为 doc.paragraphs 的闭区间索引。
    """
    bounds = _determine_body_bounds_by_title_and_signature(doc, report_title=report_title)
    if bounds is None:
        return None
    
    start_idx, end_idx = bounds
    
    # 验证边界合理性
    if start_idx < 0 or end_idx >= len(doc.paragraphs) or start_idx > end_idx:
        logger.warning("正文边界异常: start=%s, end=%s, total=%s", 
                      start_idx, end_idx, len(doc.paragraphs))
        return None
    
    logger.info("基于题名和签字确定正文范围：段落 [%s, %s]", start_idx, end_idx)
    return start_idx, end_idx


def resolve_slice_from_title_and_signature(
    doc: DocumentObject,
    report_title: Optional[str] = None,
) -> Optional[Dict]:
    """
    基于报告题名和评阅人签字确定正文段落范围（与 structure_converter 约定一致：
    跳过 idx <= content_start_idx 的段；跳过 idx >= content_end_idx 的段）。
    成功返回含 paper_body_anchor_applied 等字段的 dict；失败返回 None。
    """
    bounds = find_paper_body_paragraph_bounds(doc, report_title=report_title)
    if not bounds:
        return None
    start_inc, end_inc = bounds
    return {
        "template_end_idx": start_inc - 1,
        "content_start_idx": start_inc - 1,
        "content_end_idx": end_inc + 1,
        "paper_body_anchor_applied": True,
        # 允许参考文献标题后紧跟“表格型文献表”：表格锚点段落可能等于 end_inc，本处取 end_inc+1 做开区间上界
        "paper_body_table_anchor_max_exclusive": end_inc + 1,
    }


def merge_anchor_slice_into_template_slice(
    doc: DocumentObject, base_slice: Dict,
) -> Optional[Dict]:
    """兼容测试与旧调用：在 base_slice 上覆盖锚点范围；锚点失败返回 None。"""
    resolved = resolve_slice_from_title_and_signature(doc)
    if not resolved:
        return None
    out = dict(base_slice)
    out.update(resolved)
    return out


def _table_to_markdown(table: Table) -> str:
    rows: List[List[str]] = []
    for row in table.rows:
        row_data = []
        for cell in row.cells:
            cell_text = " ".join(
                p.text.strip() for p in cell.paragraphs if p.text.strip()
            )
            row_data.append(cell_text)
        rows.append(row_data)
    if not rows:
        return ""
    max_cols = max(len(r) for r in rows)
    norm: List[List[str]] = []
    for row in rows:
        cleaned = []
        for cell in row:
            c = " ".join(str(cell).split())
            c = c.replace("|", "\\|").replace("\n", " ").replace("\r", "")
            cleaned.append(c)
        cleaned.extend([""] * (max_cols - len(cleaned)))
        norm.append(cleaned[:max_cols])
    lines = []
    lines.append("| " + " | ".join(norm[0]) + " |")
    lines.append("| " + " | ".join(["---"] * max_cols) + " |")
    for r in norm[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _image_placeholders_for_paragraph(paragraph) -> List[str]:
    names: List[str] = []
    part = paragraph.part
    blips = paragraph._element.findall(
        ".//a:blip",
        {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"},
    )
    for i, blip in enumerate(blips):
        r_id = blip.get(qn("r:embed"))
        label = None
        if r_id:
            try:
                rel = part.rels[r_id]
                target = getattr(rel, "target_ref", None)
                if target:
                    label = os.path.basename(str(target))
            except (KeyError, AttributeError, TypeError):
                label = None
        if not label:
            label = f"inline_{i + 1}"
        names.append(label)
    return names


def extract_paper_body(docx_path: str) -> str:
    """
    导出从「专业术语列表」到参考文献末尾的纯文本/Markdown 字符串（表格转 Markdown，图片占位）。
    无法定位时返回空串。
    """
    doc = Document(docx_path)
    bounds = find_paper_body_paragraph_bounds(doc)
    if not bounds:
        logger.warning("extract_paper_body: 无法定位正文，返回空字符串 path=%s", docx_path)
        return ""
    start_inc, end_inc = bounds
    para_el_to_idx = _para_element_to_index(doc)
    out_chunks: List[str] = []
    last_para_idx: Optional[int] = None
    tbl_idx = -1

    for child in doc.element.body.iterchildren():
        tag = getattr(child, "tag", "")
        if tag.endswith("}p"):
            pid = para_el_to_idx.get(child)
            if pid is None:
                continue
            last_para_idx = pid
            if pid < start_inc or pid > end_inc:
                continue
            para = doc.paragraphs[pid]
            bits: List[str] = []
            for name in _image_placeholders_for_paragraph(para):
                bits.append(f"[图片: {name}]")
            raw = (para.text or "").replace("\u00a0", " ")
            text = re.sub(r"[ \t]+", " ", raw).strip()
            if text:
                bits.append(text)
            if bits:
                out_chunks.append("\n".join(bits))
        elif tag.endswith("}tbl"):
            tbl_idx += 1
            if tbl_idx >= len(doc.tables):
                continue
            anchor = last_para_idx if last_para_idx is not None else 0
            if not (start_inc <= anchor < end_inc):
                continue
            md = _table_to_markdown(doc.tables[tbl_idx])
            if md:
                out_chunks.append("\n" + md + "\n")

    return "\n\n".join(c for c in out_chunks if c).strip()

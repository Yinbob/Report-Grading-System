"""paper_body_slice：模板锚点正文范围与导出。"""
from pathlib import Path

import pytest
from docx import Document

from app.core.document_structure.paper_body_slice import (
    extract_paper_body,
    find_paper_body_paragraph_bounds,
    looks_like_bibliography_line_loose,
    merge_anchor_slice_into_template_slice,
    paragraph_contains_term_list_heading,
    paragraph_is_references_heading,
)


def test_loose_bib_line_detects_author_year():
    line = (
        "Lewis P, Perez E, Piktus A, et al. Retrieval-Augmented Generation for "
        "Knowledge-Intensive NLP Tasks[C]//Advances in Neural Information Processing "
        "Systems. 2020, 33: 9459-9474."
    )
    assert looks_like_bibliography_line_loose(line)


def test_heading_detection():
    assert paragraph_contains_term_list_heading("1. 专业术语列表")
    assert paragraph_contains_term_list_heading("一、专业术语列表")
    assert not paragraph_contains_term_list_heading("正文")
    assert paragraph_is_references_heading("8. 参考文献")
    assert not paragraph_is_references_heading("[1] Foo [J]. Bar journal 2020.")


def _build_sample_course_paper_doc() -> Document:
    d = Document()
    d.add_paragraph("评阅人签字：___________")
    d.add_paragraph("模板 专业术语列表")
    t0 = d.add_table(rows=2, cols=2)
    t0.rows[0].cells[0].text = "术语"
    t0.rows[1].cells[0].text = ""
    t0.rows[1].cells[1].text = ""
    d.add_paragraph("论文（作业）基本内容说明……")
    d.add_paragraph("1. 专业术语列表")
    t1 = d.add_table(rows=2, cols=2)
    t1.rows[0].cells[0].text = "术语"
    t1.rows[1].cells[0].text = "1 多模态虚假信息"
    d.add_paragraph("2. 正文章节")
    d.add_paragraph("这里是论述。")
    d.add_paragraph("文末示例 参考文献")
    d.add_paragraph("[0] 示例条目 [J].")
    d.add_paragraph("8. 参考文献")
    d.add_paragraph(
        "[1] Author A. Title here [J]. Journal Name, 2020, 10(2): 12-20. https://doi.org/10.1000/x"
    )
    d.add_paragraph("[2] Author B. Another [M]. Press, 2019.")
    d.add_paragraph("阅卷记录表")
    d.add_paragraph("成绩评定区")
    return d


def test_find_bounds_and_extract(tmp_path: Path):
    d = _build_sample_course_paper_doc()
    path = tmp_path / "sample.docx"
    d.save(path)

    bounds = find_paper_body_paragraph_bounds(d)
    assert bounds is not None
    start_inc, end_inc = bounds
    assert "专业术语列表" in d.paragraphs[start_inc].text
    assert end_inc < len(d.paragraphs)
    assert "阅卷记录表" not in d.paragraphs[end_inc].text
    # 签字在前：正文含「专业术语列表」起至文末
    assert "成绩评定区" in d.paragraphs[end_inc].text

    text = extract_paper_body(str(path))
    assert "多模态虚假信息" in text
    assert "这里是论述" in text
    assert "Author A" in text or "[1]" in text
    assert "阅卷记录表" in text


def test_references_without_number_prefix_still_extracted(tmp_path: Path):
    """
    参考文献序号若为交叉引用/域，python-docx 读取时可能缺失编号。
    该场景下仍应尽量把参考文献条目纳入正文范围，避免“参考文献没提取到”。
    """
    d = Document()
    d.add_paragraph("评阅人签字：___________")
    d.add_paragraph("1. 专业术语列表")
    d.add_paragraph("术语A - TermA")
    d.add_paragraph("8. 参考文献")
    d.add_paragraph("Author A. Title here [J]. Journal Name, 2020, 10(2): 12-20. https://doi.org/10.1000/x")
    d.add_paragraph("张三. 《时间序列预测》[M]. 北京: 某出版社, 2019.")
    d.add_paragraph("阅卷记录表")

    path = tmp_path / "no_numbered_refs.docx"
    d.save(path)

    text = extract_paper_body(str(path))
    assert "Author A" in text
    assert "张三" in text


def test_late_template_term_list_candidate_is_ignored():
    d = Document()
    d.add_paragraph("1. 专业术语列表")
    t = d.add_table(rows=2, cols=2)
    t.rows[0].cells[0].text = "术语"
    t.rows[1].cells[0].text = "1 多模态虚假信息"
    d.add_paragraph("这是正文开头")
    d.add_paragraph("8. 参考文献")
    d.add_paragraph("[1] Author A. Title")
    d.add_paragraph("模板 专业术语列表")
    t2 = d.add_table(rows=2, cols=2)
    t2.rows[0].cells[0].text = "术语"
    t2.rows[1].cells[0].text = "1 模板说明"

    bounds = find_paper_body_paragraph_bounds(d)
    assert bounds is not None
    start_inc, end_inc = bounds
    assert start_inc == 0
    assert end_inc == 4  # 新的逻辑：没有题名和签字，整个文档作为正文
    assert "模板 专业术语列表" in [p.text for p in d.paragraphs[start_inc : end_inc + 1]]


def test_fallback_to_first_non_template_paragraph_without_term_list(tmp_path: Path):
    d = Document()
    d.add_paragraph("评阅人签字：___________")
    d.add_paragraph("引言：本文介绍……")
    d.add_paragraph("8. 参考文献")
    d.add_paragraph("[1] Author A. Title")

    bounds = find_paper_body_paragraph_bounds(d)
    assert bounds is not None
    start_inc, end_inc = bounds
    assert start_inc == 1
    assert "引言" in d.paragraphs[start_inc].text

    path = tmp_path / "no_term_list.docx"
    d.save(path)
    body_text = extract_paper_body(str(path))
    assert "引言：本文介绍" in body_text
    assert "评阅人签字" not in body_text


def test_title_and_signature_based_bounds():
    """测试基于题名和签字的正文范围确定"""
    # 测试1: 签字段先于题名段，正文含题目段至结尾
    d1 = Document()
    d1.add_paragraph("评阅人签字：___________")
    d1.add_paragraph("报告题名：测试论文")
    d1.add_paragraph("正文内容1")
    d1.add_paragraph("正文内容2")
    
    bounds1 = find_paper_body_paragraph_bounds(d1)
    assert bounds1 is not None
    start1, end1 = bounds1
    assert start1 == 1  # 含题目段
    assert end1 == 3    # 最后一段
    
    # 测试2: 签字在前边但题名在后面，从题名之后开始到结尾
    d2 = Document()
    d2.add_paragraph("评阅人签字：___________")
    d2.add_paragraph("引言")
    d2.add_paragraph("报告题名：测试论文")
    d2.add_paragraph("正文内容1")
    d2.add_paragraph("正文内容2")
    
    bounds2 = find_paper_body_paragraph_bounds(d2)
    assert bounds2 is not None
    start2, end2 = bounds2
    assert start2 == 2  # 含题目段
    assert end2 == 4    # 最后一段
    
    # 测试3: 签字在前边，没有题名，从签字之后到结尾
    d3 = Document()
    d3.add_paragraph("评阅人签字：___________")
    d3.add_paragraph("引言")
    d3.add_paragraph("正文内容1")
    d3.add_paragraph("正文内容2")
    
    bounds3 = find_paper_body_paragraph_bounds(d3)
    assert bounds3 is not None
    start3, end3 = bounds3
    assert start3 == 1  # 签字后第一段
    assert end3 == 3    # 最后一段
    
    # 测试4: 签字在后边位置，从题名后的正文段落到签字前
    d4 = Document()
    d4.add_paragraph("报告题名：测试论文")
    d4.add_paragraph("正文内容1")
    d4.add_paragraph("正文内容2")
    d4.add_paragraph("评阅人签字：___________")
    
    bounds4 = find_paper_body_paragraph_bounds(d4)
    assert bounds4 is not None
    start4, end4 = bounds4
    assert start4 == 0  # 含题目段
    assert end4 == 2    # 签字前一段
    
    # 测试5: 签字在后边，没有题名，从开头到签字前
    d5 = Document()
    d5.add_paragraph("引言")
    d5.add_paragraph("正文内容1")
    d5.add_paragraph("正文内容2")
    d5.add_paragraph("评阅人签字：___________")
    
    bounds5 = find_paper_body_paragraph_bounds(d5)
    assert bounds5 is not None
    start5, end5 = bounds5
    assert start5 == 0  # 第一段
    assert end5 == 2    # 签字前一段
    
    # 测试6: 只有题名，从题名后到结尾
    d6 = Document()
    d6.add_paragraph("引言")
    d6.add_paragraph("报告题名：测试论文")
    d6.add_paragraph("正文内容1")
    d6.add_paragraph("正文内容2")
    
    bounds6 = find_paper_body_paragraph_bounds(d6)
    assert bounds6 is not None
    start6, end6 = bounds6
    assert start6 == 1  # 含题目段
    assert end6 == 3

    # 测试7: 签字在前，题目在后，且签字出现在文档中间附近
    d7 = Document()
    for _ in range(30):
        d7.add_paragraph("填充段落")
    d7.add_paragraph("评阅人签字：___________")
    d7.add_paragraph("填充段落")
    d7.add_paragraph("报告题名：测试论文")
    d7.add_paragraph("正文内容1")
    d7.add_paragraph("正文内容2")

    bounds7 = find_paper_body_paragraph_bounds(d7)
    assert bounds7 is not None
    start7, end7 = bounds7
    assert start7 == 32  # 含题目段
    assert end7 == 34

    # 测试8: 都没有，整个文档
    d7 = Document()
    d7.add_paragraph("引言")
    d7.add_paragraph("正文内容1")
    d7.add_paragraph("正文内容2")
    
    bounds7 = find_paper_body_paragraph_bounds(d7)
    assert bounds7 is not None
    start7, end7 = bounds7
    assert start7 == 0  # 第一段
    assert end7 == 2    # 最后一段


def test_signature_forward_after_title_yields_body_to_end():
    """题名先于签字，且签字段落在全文前半 → 正文为题名下一行至文末。"""
    d = Document()
    d.add_paragraph("封面")
    d.add_paragraph("报告题名：前半区测试")
    for _ in range(6):
        d.add_paragraph("中间段")
    d.add_paragraph("评阅人签字：___________")
    for _ in range(9):
        d.add_paragraph("后半填充")
    bounds = find_paper_body_paragraph_bounds(d)
    assert bounds is not None
    start, end = bounds
    assert start == 1
    assert end == len(d.paragraphs) - 1


def test_title_matching_uses_filename_report_title():
    """测试使用文件名中的题目定位文档中的实际题目段落。"""
    title = "基于多模态的虚假信息检测"
    d = Document()
    d.add_paragraph("评阅人签字：___________")
    d.add_paragraph("论文（作业）题目：基于多模态的虚假信息检测")
    d.add_paragraph("正文开始")
    d.add_paragraph("这是正文内容")

    bounds = find_paper_body_paragraph_bounds(d, report_title=title)
    assert bounds is not None
    start, end = bounds
    assert start == 1
    assert end == 3
    assert "论文（作业）题目" in d.paragraphs[start].text


def test_report_title_strict_matching_does_not_match_similar_body_sentence():
    """
    题名强匹配：不能因为正文句“包含部分关键词/相似表述”而把正文句误判为题名。
    同时允许「题目：xxx」形式的“标签+题名”强匹配。
    """
    title = "大模型幻觉检测及缓解研究综述"
    d = Document()
    d.add_paragraph("评阅人签字：___________")
    d.add_paragraph("未来发展方面，大模型幻觉检测与缓解技术可能会向以下方向演进：")
    d.add_paragraph("题目：大模型幻觉检测及缓解研究综述")
    d.add_paragraph("正文内容1")
    bounds = find_paper_body_paragraph_bounds(d, report_title=title)
    assert bounds is not None
    start, end = bounds
    assert start == 2
    assert end == 3


def test_merge_anchor_overrides_slice():
    d = _build_sample_course_paper_doc()
    bounds = find_paper_body_paragraph_bounds(d)
    assert bounds is not None
    start_inc, end_inc = bounds
    base = {
        "template_end_idx": 0,
        "content_start_idx": 0,
        "content_end_idx": None,
    }
    merged = merge_anchor_slice_into_template_slice(d, base)
    assert merged is not None
    assert merged["content_start_idx"] == start_inc - 1
    assert merged["content_end_idx"] == end_inc + 1
    assert merged["paper_body_anchor_applied"] is True
    assert merged["paper_body_table_anchor_max_exclusive"] == end_inc + 1

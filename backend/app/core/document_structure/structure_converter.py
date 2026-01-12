"""
文档结构化数据转换器
将Word文档转换为完整的结构化数据（包含格式信息）
"""
import re
import os
from typing import Dict, Optional, List
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_PARAGRAPH_ALIGNMENT
from pathlib import Path
from datetime import datetime
from app.core.file_processor.processor import FileProcessor
from app.utils.logger import get_logger

logger = get_logger("structure_converter")


class DocumentStructureConverter:
    """文档结构化数据转换器"""
    
    def __init__(self):
        self.file_processor = FileProcessor()
    
    async def _extract_report_title_from_filename(self, filename: str) -> Optional[str]:
        """
        从文件名中提取报告标题，使用大模型
        
        Args:
            filename: 文件名
            
        Returns:
            报告标题，如果无法提取则返回None
        """
        try:
            from app.core.metadata_extractor.extractor import MetadataExtractor
            extractor = MetadataExtractor()
            metadata = await extractor.extract_from_filename(filename)
            return metadata.get('assignment_title')
        except Exception as e:
            logger.debug(f"使用大模型提取报告标题失败: {str(e)}")
            return None
    
    def _find_report_title_in_document(self, doc: Document, report_title: str) -> Optional[int]:
        def normalize_text(text: str) -> str:
            text = re.sub(r'\s+', '', text)
            text = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', text)
            return text
        
        normalized_title = normalize_text(report_title)
        
        for idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if not text:
                continue
            
            if report_title in text:
                return idx
            
            normalized_text = normalize_text(text)
            if normalized_title in normalized_text or normalized_text in normalized_title:
                return idx
            
            if len(normalized_title) > 5:
                half_len = len(normalized_title) // 2
                title_part1 = normalized_title[:half_len]
                title_part2 = normalized_title[half_len:]
                
                if title_part1 in normalized_text or title_part2 in normalized_text:
                    return idx
        
        return None
    
    def _find_all_report_title_positions(self, doc: Document, report_title: str) -> List[int]:
        """
        在文档中查找所有报告标题出现的位置
        只使用"去除空格和标点后的匹配"方式
        
        Returns:
            所有找到的段落索引列表（从0开始）
        """
        positions = []
        def normalize_text(text: str) -> str:
            """去除空格和标点符号，用于匹配"""
            text = re.sub(r'\s+', '', text)
            text = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', text)
            return text
        
        normalized_title = normalize_text(report_title)
        
        for idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if not text:
                continue
            
            # 只使用去除空格和标点后的匹配
            normalized_text = normalize_text(text)
            if normalized_title in normalized_text or normalized_text in normalized_title:
                positions.append(idx)
        
        return positions
    
    def _verify_content_start_position(self, doc: Document, title_index: int) -> bool:
        """
        验证某个标题位置是否是真正的正文开始位置
        
        验证方法：
        1. 检查标题后面是否有实际的章节内容（通过章节关键词）
        2. 检查标题是否在模板区域内（前100个段落，约5页）
        
        Args:
            doc: Word文档对象
            title_index: 标题所在的段落索引
            
        Returns:
            True表示可能是正文开始位置，False表示可能是模板位置
        """
        # 章节关键词列表
        section_keywords = [
            '专业术语', '发展历史', '相关理论', '技术介绍', '算法介绍',
            '应用案例', '未来趋势', '发展趋势', '参考文献', '必读著作',
            '术语列表', '理论基础', '技术概述', '摘要', '引言'
        ]
        
        # 模板区域通常是前3页（约60个段落）
        template_region = 60
        
        # 检查标题后面是否有章节关键词（统一验证逻辑）
        # 搜索范围：标题后50个段落，但不超过文档末尾
        search_end = min(title_index + 50, len(doc.paragraphs))
        found_section_keyword = False
        
        for idx in range(title_index + 1, search_end):
            text = doc.paragraphs[idx].text.strip()
            if not text:
                continue
            
            # 检查是否包含章节关键词
            for keyword in section_keywords:
                if keyword in text and len(text) < 100:  # 章节标题通常较短
                    # 如果找到章节关键词，说明这个位置后面有实际内容
                    found_section_keyword = True
                    break
            
            if found_section_keyword:
                break
        
        # 如果标题在模板区域内（前100个段落）
        if title_index < template_region:
            # 必须找到章节关键词才认为是正文开始位置
            return found_section_keyword
        else:
            # 如果标题不在模板区域内（超过前100个段落）
            # 如果找到章节关键词，肯定是正文开始位置
            # 如果没找到，也可能是因为标题后面就是正文内容，所以也返回True
            return True
    
    def _extract_paragraph_format(self, para) -> Dict:
        format_info = {
            "font_name": None,
            "font_size": None,
            "bold": False,
            "italic": False,
            "underline": False,
            "style": None
        }
        
        if para.style:
            format_info["style"] = para.style.name if para.style.name else None
        
        if para.runs:
            run = para.runs[0]
            font = run.font
            
            if font.name:
                format_info["font_name"] = font.name
            
            if font.size:
                format_info["font_size"] = font.size.pt if font.size else None
            
            format_info["bold"] = font.bold is True
            format_info["italic"] = font.italic is True
            format_info["underline"] = font.underline is not None
        
        return format_info
    
    def _detect_section_level(self, text: str) -> Optional[int]:
        """
        检测章节层级（1-5级）
        
        规则：
        - 一级标题：一、二、三（中文数字+顿号）
        - 二级标题：1.、2.、3.（数字+点）或其他子标题格式
        
        Args:
            text: 段落文本
            
        Returns:
            章节层级（1-5），如果不是章节标题则返回None
        """
        text = text.strip()
        if not text or len(text) > 100:
            return None
        
        # 排除模式
        exclude_patterns = [
            r'^研究生课程考核',
            r'^论文\(作业\)基本内容',
            r'^\([一二三四五六七八九十]+\)',
            r'^评阅人',
            r'^提交时间',
            r'^学号',
            r'^姓名',
        ]
        for pattern in exclude_patterns:
            if re.match(pattern, text):
                return None
        
        # 一级标题：中文数字+顿号（一、二、三、四、五、六、七、八、九、十）
        # 这是大章节标题
        level1_patterns = [
            r'^第[一二三四五六七八九十]+章',
            r'^第[一二三四五六七八九十]+部分',
            r'^[一二三四五六七八九十]+[、．]',  # 一、二、三、
        ]
        for pattern in level1_patterns:
            if re.match(pattern, text):
                return 1
        
        # 二级标题：数字+点（1.、2.、3.）或其他多级编号
        # 这些是大章节下的小标题，不是大章节
        level2_patterns = [
            r'^\d+\.\d+[\.、\s]',  # 1.1、1.2
            r'^\d+[\.、]\d+[\.、\s]',  # 1.1、1.2
            r'^\d+[\.、\s]',  # 1.、2.、3. （注意：这是二级标题，不是一级）
        ]
        for pattern in level2_patterns:
            if re.match(pattern, text):
                return 2
        
        # 三级：1.1.1 或 1.1.1.
        level3_patterns = [
            r'^\d+\.\d+\.\d+[\.、\s]',
        ]
        for pattern in level3_patterns:
            if re.match(pattern, text):
                return 3
        
        # 四级：1.1.1.1
        level4_patterns = [
            r'^\d+\.\d+\.\d+\.\d+[\.、\s]',
        ]
        for pattern in level4_patterns:
            if re.match(pattern, text):
                return 4
        
        # 根据格式特征判断（字体大小、加粗等）
        return None
    
    def _is_section_header(self, para, format_info: Dict, expected_sections: Optional[List[str]] = None) -> bool:
        """
        判断段落是否是章节标题（改进版）
        根据期望章节列表或默认列表进行识别
        
        Args:
            para: 段落对象
            format_info: 格式信息
            expected_sections: 期望的章节列表（从评分规则中获取），如果为None则使用默认列表
            
        Returns:
            是否是章节标题
        """
        text = para.text.strip()
        if not text:
            return False
        
        if len(text) > 100:
            return False
        
        # 规范化文本：移除中文数字编号前缀（一、二、三...）
        normalized_text = re.sub(r'^[一二三四五六七八九十]+[、．\s]*', '', text)
        normalized_text = normalized_text.strip()
        
        # 如果提供了期望章节列表，使用它；否则使用默认的固定列表（向后兼容）
        if expected_sections:
            # 使用期望章节列表进行匹配
            for section_title in expected_sections:
                if not section_title or not isinstance(section_title, str):
                    continue
                # 精确匹配
                if normalized_text == section_title:
                    return True
                # 规范化匹配（去除标点符号和空格）
                try:
                    normalized_section = self._normalize_section_name(section_title)
                    normalized_para = self._normalize_section_name(normalized_text)
                    if normalized_section == normalized_para:
                        return True
                except Exception as e:
                    # 如果规范化失败，继续下一个章节
                    logger.warning(f"规范化章节名称时出错: {e}, section_title: {section_title}", exc_info=True)
                    continue
        else:
            # 默认的固定章节标题（向后兼容）
            fixed_sections = [
                '专业术语列表',
                '发展历史',
                '相关理论、技术及算法介绍',
                '应用案例及分析',
                '相关技术的未来发展趋势及你的评价',  # 标准格式
                '相关技术的未来发展及我的评价',  # 文档中的实际格式
                '必读经典论文',
                '必读经典著作',
                '参考文献'
            ]
            
            # 检查是否匹配固定的章节标题
            for section_title in fixed_sections:
                if normalized_text == section_title:
                    return True
        
        return False
    
    def _normalize_section_name(self, text: str) -> str:
        """
        规范化章节名称，移除编号前缀
        
        Args:
            text: 原始章节文本
            
        Returns:
            规范化后的章节名称
        """
        if not text or not isinstance(text, str):
            return ""
        
        # 移除各种编号前缀
        patterns = [
            r'^第[一二三四五六七八九十]+章[\.、\s]*',
            r'^第[一二三四五六七八九十]+部分[\.、\s]*',
            r'^[\d]+\.\d+\.\d+\.\d+[\.、\s]+',  # 四级编号
            r'^[\d]+\.\d+\.\d+[\.、\s]+',  # 三级编号
            r'^[\d]+\.\d+[\.、\s]+',  # 二级编号
            r'^[\d]+[\.、\s]+',  # 一级编号
            r'^[一二三四五六七八九十百千万]+[\.、\s]+',  # 中文编号
        ]
        
        for pattern in patterns:
            text = re.sub(pattern, '', text)
        
        # 移除常见的标点符号
        text = text.strip('：:、，,。.')
        return text.strip()
    
    def _fuzzy_match_section_name(self, section_name: str, expected_sections: List[str]) -> Optional[str]:
        """
        模糊匹配章节名称
        
        Args:
            section_name: 实际章节名称
            expected_sections: 期望的章节列表
            
        Returns:
            匹配到的期望章节名称，如果没有匹配则返回None
        """
        if not expected_sections:
            return None
        
        # 规范化实际章节名称
        normalized_actual = self._normalize_section_name(section_name).lower()
        normalized_actual = re.sub(r'[：:、，,。.（）()【】\[\]《》\s]', '', normalized_actual)
        
        best_match = None
        best_score = 0
        
        for expected in expected_sections:
            # 规范化期望章节名称
            normalized_expected = self._normalize_section_name(expected).lower()
            normalized_expected = re.sub(r'[：:、，,。.（）()【】\[\]《》\s]', '', normalized_expected)
            
            # 完全匹配
            if normalized_actual == normalized_expected:
                return expected
            
            # 包含匹配
            if normalized_actual in normalized_expected or normalized_expected in normalized_actual:
                score = min(len(normalized_actual), len(normalized_expected)) / max(len(normalized_actual), len(normalized_expected))
                if score > best_score:
                    best_score = score
                    best_match = expected
            
            # 关键词匹配（至少包含2个关键词）
            actual_keywords = set(re.findall(r'[\u4e00-\u9fa5]{2,}', normalized_actual))
            expected_keywords = set(re.findall(r'[\u4e00-\u9fa5]{2,}', normalized_expected))
            common_keywords = actual_keywords & expected_keywords
            if len(common_keywords) >= 2:
                score = len(common_keywords) / max(len(actual_keywords), len(expected_keywords), 1)
                if score > best_score:
                    best_score = score
                    best_match = expected
        
        # 如果匹配度超过0.6，返回最佳匹配
        if best_score >= 0.6:
            return best_match
        
        return None
    
    async def _detect_content_start(self, doc: Document, filename: str, start_from_page: Optional[int] = None) -> int:
        """
        智能检测文档内容开始位置（跳过模板页）
        
        使用多种策略：
        1. 如果提供了 start_from_page，优先使用基于页数的估算方法
        2. 通过报告标题定位（最准确）- 使用第二个匹配位置进行切分
        3. 通过章节关键词定位（如"专业术语"、"发展历史"等）
        4. 使用默认估算方法（每页约20个段落，跳过前5页）
        
        Args:
            doc: Word文档对象
            filename: 文件名
            start_from_page: 可选，从第几页开始（1-indexed），如果提供则优先使用此方法
        
        Returns:
            内容开始的段落索引（从0开始）
        """
        # 策略0: 如果明确指定了 start_from_page，优先使用基于页数的估算方法
        # 这种方式类似于 parse_docx 函数的处理逻辑
        if start_from_page is not None and start_from_page > 0:
            paragraphs_per_page = 20  # 每页约20个段落（与 parse_docx 保持一致）
            start_paragraph = (start_from_page - 1) * paragraphs_per_page
            return min(start_paragraph, len(doc.paragraphs))
        
        # 策略1: 通过报告标题定位（使用第二个匹配位置进行切分）
        report_title = await self._extract_report_title_from_filename(filename)
        if report_title:
            # 找到所有匹配的标题位置（使用去除空格和标点后的匹配）
            title_positions = self._find_all_report_title_positions(doc, report_title)
            
            if title_positions:
                # 如果找到多个位置，使用第二个位置（索引为1）进行切分
                if len(title_positions) >= 2:
                    # 第二个匹配位置（索引为1）
                    second_position = title_positions[1]
                    return second_position + 1  # 返回标题后面的段落索引
                elif len(title_positions) == 1:
                    # 如果只有一个位置，验证后使用
                    if self._verify_content_start_position(doc, title_positions[0]):
                        return title_positions[0] + 1
        
        # 策略2: 通过章节关键词定位（识别第一个实际章节）
        section_keywords = [
            '专业术语', '发展历史', '相关理论', '技术介绍', '算法介绍',
            '应用案例', '未来趋势', '发展趋势', '参考文献', '必读著作',
            '术语列表', '理论基础', '技术概述'
        ]
        
        # 估算前5页的段落数（每页约20个段落）
        estimated_template_paragraphs = 5 * 12  # 前5页约100个段落
        search_start = min(estimated_template_paragraphs, len(doc.paragraphs))
        
        for idx in range(search_start):
            text = doc.paragraphs[idx].text.strip()
            if not text:
                continue
            
            # 检查是否包含章节关键词
            for keyword in section_keywords:
                if keyword in text and len(text) < 100:  # 章节标题通常较短
                    # 找到第一个章节标题，返回其索引作为内容开始
                    return idx
        
        # 策略3: 如果没有找到，使用默认估算方法（跳过前3页，约60个段落）
        paragraphs_per_page = 20
        default_start_paragraphs = 60  # 默认跳过前60个段落（约3页）
        estimated_start = default_start_paragraphs
        return min(estimated_start, len(doc.paragraphs))
    
    async def convert_to_structured_data(self, file_path: str, filename: str, start_from_page: Optional[int] = None, expected_sections: Optional[List[str]] = None) -> Dict:
        """
        将文档转换为结构化数据（支持 .docx 和 .doc）
        
        Args:
            file_path: 文档文件路径
            filename: 文件名
            start_from_page: 已废弃，保留以兼容旧代码
            expected_sections: 期望的章节列表（从评分规则中获取），如果为None则使用默认列表
        
        Returns:
            结构化数据字典
        """
        file_path_lower = file_path.lower()
        
        # 如果是 .doc 文件，使用简化的文本解析方式
        if file_path_lower.endswith('.doc'):
            return self._convert_doc_to_structured_data(file_path, filename, expected_sections)
        
        # .docx 文件使用原有的完整解析方式
        doc = self.file_processor.read_docx(file_path)
        
        paragraphs = []
        section_headers = []
        
        metadata = {
            "filename": filename,
            "total_paragraphs": len(doc.paragraphs),
            "total_tables": len(doc.tables)
        }
        
        # 检测内容开始位置（基于报告标题的第二个匹配位置）
        content_start_idx = await self._detect_content_start(doc, filename, start_from_page)
        
        # 查找需要过滤的内容范围
        # 从"论文（作业）基本内容、写作格式要求和成绩评定"到"评阅人签字："
        filter_start_keywords = [
            "论文（作业）基本内容、写作格式要求和成绩评定",
            "论文基本内容、写作格式要求和成绩评定",
            "作业基本内容、写作格式要求和成绩评定"
        ]
        filter_end_keywords = [
            "评阅人签字：",
            "评阅人签字",
            "评阅人："
        ]
        
        filter_start_idx = None
        filter_end_idx = None
        
        # 查找过滤范围的起始和结束位置
        for idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if filter_start_idx is None:
                # 查找起始位置
                for keyword in filter_start_keywords:
                    if keyword in text:
                        filter_start_idx = idx
                        break
            elif filter_end_idx is None:
                # 查找结束位置（必须在起始位置之后）
                if idx > filter_start_idx:
                    for keyword in filter_end_keywords:
                        if keyword in text:
                            filter_end_idx = idx
                            break

        # 预先计算每个表格在文档中对应的“锚点段落索引”
        # 说明：python-docx 的 cell.paragraphs 不属于 doc.paragraphs，直接对比 _element 通常会失败
        # 因此这里用 document body 的元素顺序（p / tbl）来把每个 tbl 映射到它前一个段落索引
        table_anchor_map = self._get_table_anchor_paragraph_indices(doc)
        
        # 遍历所有段落，只进行基本预处理（步骤1和2）
        # 只处理内容开始位置之后的段落（跳过模板格式要求）
        for idx, para in enumerate(doc.paragraphs):
            # 跳过内容开始位置之前的所有段落（模板格式要求）
            if idx < content_start_idx:
                continue
            text = para.text.strip()
            
            # 步骤2: 跳过需要过滤的内容范围（包括起始和结束段落）
            if filter_start_idx is not None and filter_end_idx is not None:
                if filter_start_idx <= idx <= filter_end_idx:
                    continue
            
            # 只保留基本段落信息
            paragraph_data = {
                "index": idx,
                "text": text,
                "is_empty": not text
            }
            
            paragraphs.append(paragraph_data)
        
        # 提取表格数据（在过滤之后，只提取正文区域的表格）
        tables_data = []
        for table_idx, table in enumerate(doc.tables):
            # 确定表格位置（优先使用 body 顺序映射，失败时回退估算）
            table_paragraph_index = table_anchor_map.get(table_idx)
            if table_paragraph_index is None:
                table_paragraph_index = min(table_idx * 10, len(doc.paragraphs) - 1)
            
            # 过滤：跳过内容开始位置之前的表格（模板区域的表格）
            if table_paragraph_index < content_start_idx:
                continue
            
            # 过滤：跳过需要过滤的内容范围内的表格
            if filter_start_idx is not None and filter_end_idx is not None:
                if filter_start_idx <= table_paragraph_index <= filter_end_idx:
                    continue
            
            table_info = {
                "index": table_idx,
                "paragraph_index": table_paragraph_index,
                "rows": len(table.rows),
                "cols": len(table.columns) if table.rows else 0,
                "data": []
            }
            
            # 提取表格数据
            for row in table.rows:
                row_data = []
                for cell in row.cells:
                    cell_text = ' '.join([p.text.strip() for p in cell.paragraphs if p.text.strip()])
                    row_data.append(cell_text)
                table_info["data"].append(row_data)
            
            tables_data.append(table_info)
        
        # 保存预处理后的数据为Word格式（用于调试）- 只包含步骤1和2的结果
        filter_info = {
            "filter_start_idx": filter_start_idx,
            "filter_end_idx": filter_end_idx,
            "filtered_count": (filter_end_idx - filter_start_idx + 1) if (filter_start_idx is not None and filter_end_idx is not None) else 0
        }
        self._save_preprocessed_data_as_word_simple(paragraphs, tables_data, filter_info, file_path, filename)
        
        # 继续处理：为章节提取准备完整的段落信息（包含格式）
        paragraphs_with_format = []
        section_headers = []
        
        for idx, para in enumerate(doc.paragraphs):
            # 跳过内容开始位置之前的所有段落（模板格式要求）
            if idx < content_start_idx:
                continue
                
            text = para.text.strip()
            
            # 跳过需要过滤的内容范围
            if filter_start_idx is not None and filter_end_idx is not None:
                if filter_start_idx <= idx <= filter_end_idx:
                    continue
            
            # 提取格式信息
            format_info = self._extract_paragraph_format(para)
            is_section_header = self._is_section_header(para, format_info, expected_sections)
            
            paragraph_data = {
                "index": idx,
                "text": text,
                "is_empty": not text,
                "format": format_info,
                "is_section_header": is_section_header,
                "section_name": None
            }
            
            if is_section_header:
                section_name = self._normalize_section_name(text)
                paragraph_data["section_name"] = section_name
                section_headers.append({
                    "index": idx,
                    "text": text,
                    "section_name": section_name,
                    "format": format_info
                })
            
            paragraphs_with_format.append(paragraph_data)
        
        # 重构的章节提取逻辑：只提取一级章节（中文数字章节），二级及以下章节归属到一级章节
        sections = {}
        current_top_level_section = None  # 当前的一级章节 (section_name, start_idx, content_indices)
        
        for para_data in paragraphs_with_format:
            idx = para_data["index"]
            
            if para_data["is_section_header"]:
                section_name = para_data["section_name"]
                
                if not section_name:
                    continue
                
                # 检测章节层级
                level = self._detect_section_level(para_data["text"])
                if level is None:
                    level = 1  # 默认层级
                
                # 只处理一级章节（level=1，即中文数字章节：一、二、三...）
                if level == 1:
                    # 如果之前有一级章节，先保存它
                    if current_top_level_section is not None:
                        prev_section_name, prev_start_idx, prev_content_indices = current_top_level_section
                        sections[prev_section_name] = {
                            "start_index": prev_start_idx,
                            "end_index": idx - 1,
                            "paragraph_indices": prev_content_indices.copy(),
                            "content": None,
                            "section_name": prev_section_name,
                            "level": 1
                        }
                    
                    # 开始新的一级章节
                    current_top_level_section = (section_name, idx, [])
                # 对于二级及以下章节（level > 1），不创建新章节，内容归属到当前一级章节
                # 这些章节标题本身也会被添加到当前一级章节的内容中
            else:
                # 非章节标题段落，归属到当前一级章节
                if current_top_level_section and para_data["text"]:
                    # 检查是否是有效内容（非空且不是纯标点）
                    text = para_data["text"].strip()
                    if text and len(text) > 0:
                        # 添加到当前一级章节的内容
                        current_top_level_section[2].append(idx)
        
        # 处理最后一个一级章节
        if current_top_level_section is not None:
            section_name, start_idx, content_indices = current_top_level_section
            # 使用最后一个段落的原始索引（不是过滤后列表的索引）
            last_end_idx = paragraphs_with_format[-1]["index"] if paragraphs_with_format else start_idx
            sections[section_name] = {
                "start_index": start_idx,
                "end_index": last_end_idx,
                "paragraph_indices": content_indices.copy(),
                "content": None,
                "section_name": section_name,
                "level": 1
            }
        
        # 改进的表格位置计算（在过滤之后提取表格数据）
        tables = []
        for table_idx, table in enumerate(doc.tables):
            # 确定表格位置（优先使用 body 顺序映射，失败时回退估算）
            table_paragraph_index = table_anchor_map.get(table_idx)
            if table_paragraph_index is None:
                table_paragraph_index = min(table_idx * 10, len(doc.paragraphs) - 1)
            
            # 过滤：跳过内容开始位置之前的表格（模板区域的表格）
            if table_paragraph_index < content_start_idx:
                continue
            
            # 过滤：跳过需要过滤的内容范围内的表格
            if filter_start_idx is not None and filter_end_idx is not None:
                if filter_start_idx <= table_paragraph_index <= filter_end_idx:
                    continue
            
            table_data = {
                "index": table_idx,
                "paragraph_index": table_paragraph_index,
                "rows": len(table.rows),
                "cols": len(table.columns) if table.rows else 0,
                "data": []
            }
            
            # 提取表格数据
            for row in table.rows:
                row_data = []
                for cell in row.cells:
                    # 提取单元格中的所有文本（包括段落和嵌套表格）
                    cell_text_parts = []
                    for para in cell.paragraphs:
                        para_text = para.text.strip()
                        if para_text:
                            cell_text_parts.append(para_text)
                    # 如果单元格中有嵌套表格，也提取其文本内容
                    if cell.tables:
                        for nested_table in cell.tables:
                            nested_text_parts = []
                            for nested_row in nested_table.rows:
                                nested_row_text = ' | '.join([c.text.strip() for c in nested_row.cells])
                                if nested_row_text:
                                    nested_text_parts.append(nested_row_text)
                            if nested_text_parts:
                                cell_text_parts.append('[' + '; '.join(nested_text_parts) + ']')
                    cell_text = ' '.join(cell_text_parts) if cell_text_parts else ''
                    row_data.append(cell_text)
                table_data["data"].append(row_data)
            
            tables.append(table_data)
        
        # 改进的内容提取：确保正确提取章节内容
        # 使用已使用的表格集合，避免表格重复归属到多个章节
        used_tables = set()  # 记录已使用的表格索引
        
        for section_key, section_info in sections.items():
            content_parts = []
            start_idx = section_info.get("start_index", 0)
            end_idx = section_info.get("end_index", len(paragraphs_with_format) - 1)
            
            # 从起始索引到结束索引提取所有内容（包括二级标题及其内容）
            # 跳过一级章节标题本身，但包含所有其他内容
            for para_data in paragraphs_with_format:
                idx = para_data.get("index")
                
                # 只处理当前章节范围内的段落
                if idx <= start_idx:
                    continue
                if idx > end_idx:
                    break
                
                # 如果遇到下一个一级章节标题，停止提取
                if para_data.get("is_section_header", False):
                    level = self._detect_section_level(para_data.get("text", ""))
                    if level == 1:
                        # 遇到下一个一级章节，停止提取
                        break
                    # 如果是二级及以下标题，包含在内容中（作为小标题）
                
                # 提取段落文本
                para_text = para_data.get("text", "")
                if para_text and para_text.strip():
                    content_parts.append(para_text)
            
            section_info["content"] = '\n'.join(content_parts)
            
            # 如果内容仍然为空，尝试更宽松的提取策略
            if not section_info["content"]:
                start_idx = section_info.get("start_index", 0)
                # 使用原始文档的索引，而不是过滤后列表的长度
                end_idx = section_info.get("end_index", paragraphs_with_format[-1]["index"] if paragraphs_with_format else start_idx)
                
                # 对于特殊章节（参考文献、必读经典著作等），使用更宽松的提取策略
                section_name = section_info.get("section_name", "")
                special_sections = ['参考文献', '必读经典著作', '应用案例', '未来趋势', '评价']
                is_special_section = any(keyword in section_name for keyword in special_sections)
                
                # 计算搜索范围（特殊章节搜索更远）
                search_range = 50 if is_special_section else 20
                search_end_idx = start_idx + search_range  # 原始文档索引
                
                # 向后查找内容（注意：需要通过遍历查找，因为idx是原始文档索引）
                found_content = False
                for para_data in paragraphs_with_format:
                    idx = para_data.get("index")
                    if idx <= start_idx:
                        continue
                    if idx > search_end_idx:
                        break
                    
                    # 如果遇到下一个章节标题，停止搜索
                    if para_data.get("is_section_header", False):
                        # 对于特殊章节，如果已经找到一些内容，继续搜索
                        if not is_special_section or found_content:
                            break
                        # 对于特殊章节，跳过子章节标题继续搜索
                        next_section_name = para_data.get("section_name", "")
                        # 如果下一个章节是子章节（层级更高），继续搜索
                        next_level = self._detect_section_level(para_data.get("text", ""))
                        current_level = section_info.get("level", 1)
                        if next_level and next_level > current_level:
                            continue
                        else:
                            break
                    
                    para_text = para_data.get("text", "")
                    if para_text and para_text.strip():
                        # 对于特殊章节，降低最小长度要求
                        min_length = 3 if is_special_section else 5
                        if len(para_text.strip()) > min_length:
                            content_parts.append(para_text)
                            found_content = True
                            # 对于非特殊章节，找到第一个有效内容就停止
                            if not is_special_section:
                                break
                
                section_info["content"] = '\n'.join(content_parts)
                
                # 如果仍然为空，尝试从表格中提取内容（某些章节可能只有表格）
                # 不仅限于特殊章节，所有章节都应该尝试提取表格
                if not section_info["content"]:
                    # 查找该章节范围内的表格（严格范围）
                    section_tables = []
                    for table_data in tables:
                        table_idx = table_data.get("index", -1)
                        # 如果表格已经被其他章节使用，跳过
                        if table_idx in used_tables:
                            continue
                            
                        table_pos = table_data.get("paragraph_index", 0)
                        # 严格搜索范围：表格必须在章节正文范围内（不包括标题）
                        # 只搜索章节标题之后到下一个章节标题之前
                        # 注意：如果表格紧跟在章节标题后，锚点段落索引可能等于 start_idx，需要包含这种情况
                        if start_idx <= table_pos <= end_idx:
                            # 提取表格内容并转换为Markdown格式
                            table_rows = table_data.get("data", [])
                            if table_rows:
                                table_markdown = self._table_data_to_markdown(table_rows)
                                if table_markdown.strip():
                                    section_tables.append((table_pos, table_markdown))
                                    used_tables.add(table_idx)  # 标记为已使用
                    
                    # 如果找到表格，使用表格作为内容
                    if section_tables:
                        # 按位置排序
                        section_tables.sort(key=lambda x: x[0])
                        table_contents = [table_markdown for _, table_markdown in section_tables]
                        section_info["content"] = '\n\n'.join(table_contents)
            
            # 处理章节范围内的表格（转换为Markdown格式）
            # 收集章节范围内的表格（严格范围，避免重复）
            section_tables = []
            for table_data in tables:
                table_idx = table_data.get("index", -1)
                # 如果表格已经被其他章节使用，跳过
                if table_idx in used_tables:
                    continue
                    
                table_pos = table_data.get("paragraph_index", 0)
                # 严格搜索范围：表格必须在章节正文范围内（不包括标题）
                # 只搜索章节标题之后到下一个章节标题之前
                # 注意：如果表格紧跟在章节标题后，锚点段落索引可能等于 start_idx，需要包含这种情况
                if start_idx <= table_pos <= end_idx:
                    table_rows = table_data.get("data", [])
                    if table_rows:
                        table_markdown = self._table_data_to_markdown(table_rows)
                        if table_markdown.strip():
                            section_tables.append((table_pos, table_markdown))
                            used_tables.add(table_idx)  # 标记为已使用
            
            # 将表格插入到内容中（按位置排序）
            if section_tables:
                # 按段落索引排序
                section_tables.sort(key=lambda x: x[0])
                # 将表格追加到内容末尾（简化处理，避免复杂的插入逻辑）
                for _, table_markdown in section_tables:
                    content_parts.append("\n" + table_markdown + "\n")
            
            # 更新章节内容（包含表格）
            final_content = '\n'.join(content_parts)
            
            # 如果章节内容仍然为空，但找到了表格，使用表格作为内容
            if not final_content.strip() and section_tables:
                # 只使用表格内容
                table_contents = [table_markdown for _, table_markdown in section_tables]
                final_content = '\n\n'.join(table_contents)
            
            # 确保内容被设置（即使只有表格）
            section_info["content"] = final_content if final_content.strip() else ""
        
        return {
            "metadata": metadata,
            "paragraphs": paragraphs_with_format,  # 返回所有段落（包含模板页）
            "section_headers": section_headers,
            "sections": sections,
            "tables": tables
        }
    
    def _save_preprocessed_data_as_word_simple(
        self, 
        paragraphs: List[Dict],
        tables_data: List[Dict],
        filter_info: Dict,
        original_file_path: str,
        filename: str
    ):
        """
        保存预处理后的数据为Word格式（只包含步骤1和2：文档读取和过滤）
        
        Args:
            paragraphs: 预处理后的段落列表（只包含基本信息）
            tables_data: 表格数据列表
            filter_info: 过滤信息（包含过滤范围）
            original_file_path: 原始文件路径
            filename: 文件名
        """
        try:
            # 创建新文档
            doc = Document()
            
            # 添加标题
            title = doc.add_heading('预处理后的文档数据（步骤1和2）', 0)
            title.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER
            
            # 添加说明
            info_para = doc.add_paragraph()
            info_para.add_run(f'文件名: {filename}').bold = True
            info_para.add_run(f'\n处理时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
            info_para.add_run(f'\n总段落数: {len(paragraphs)}')
            info_para.add_run(f'\n总表格数: {len(tables_data)}')
            
            # 显示过滤信息
            if filter_info.get("filter_start_idx") is not None and filter_info.get("filter_end_idx") is not None:
                info_para.add_run(f'\n过滤范围: 段落 {filter_info["filter_start_idx"]} 到 {filter_info["filter_end_idx"]} (共过滤 {filter_info["filtered_count"]} 个段落)')
            else:
                info_para.add_run(f'\n过滤范围: 未找到需要过滤的内容')
            
            info_para.add_run(f'\n说明: 只进行了文档读取和模板内容过滤')
            
            doc.add_paragraph()  # 空行
            
            # 添加表格信息
            if tables_data:
                doc.add_heading('表格信息', level=1)
                for table_info in tables_data:
                    table_para = doc.add_paragraph()
                    table_para.add_run(f"表格 {table_info['index'] + 1}: ").bold = True
                    table_para.add_run(f"{table_info['rows']}行 × {table_info['cols']}列")
                    
                    # 添加表格内容
                    if table_info.get('data'):
                        table = doc.add_table(rows=len(table_info['data']), cols=table_info['cols'])
                        table.style = 'Light Grid Accent 1'
                        
                        for row_idx, row_data in enumerate(table_info['data']):
                            for col_idx, cell_text in enumerate(row_data):
                                if col_idx < table_info['cols']:
                                    table.rows[row_idx].cells[col_idx].text = cell_text[:100]  # 限制单元格文本长度
                    
                    doc.add_paragraph()  # 空行
            
            # 添加所有段落（带标记）
            doc.add_paragraph()  # 空行
            doc.add_heading('所有段落（过滤后）', level=1)
            
            for para_data in paragraphs:
                idx = para_data["index"]
                text = para_data["text"]
                is_empty = para_data.get("is_empty", False)
                
                # 创建段落
                para = doc.add_paragraph()
                
                # 添加段落索引标记
                index_run = para.add_run(f"[段落 {idx}] ")
                index_run.font.size = Pt(9)
                index_run.font.color.rgb = RGBColor(128, 128, 128)
                
                # 添加段落内容
                if text:
                    content_run = para.add_run(text)
                    # 如果原段落是空的，标记出来
                    if is_empty:
                        content_run.font.color.rgb = RGBColor(192, 192, 192)
                        content_run.italic = True
                else:
                    empty_run = para.add_run("[空段落]")
                    empty_run.font.color.rgb = RGBColor(192, 192, 192)
                    empty_run.italic = True
            
            # 保存文件
            output_dir = Path("uploads/preprocessed")
            output_dir.mkdir(parents=True, exist_ok=True)
            
            # 生成文件名（清理路径分隔符和非法字符）
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            # 移除路径分隔符，只取文件名
            base_filename = os.path.basename(filename) if '/' in filename or '\\' in filename else filename
            # 清理文件名，移除非法字符
            safe_filename = re.sub(r'[<>:"/\\|?*]', '_', base_filename.replace('.docx', '').replace(' ', '_'))
            output_filename = f"preprocessed_{safe_filename}_{timestamp}.docx"
            output_path = output_dir / output_filename
            
            doc.save(str(output_path))
            logger.debug(f"已保存预处理后的数据到: {output_path}")
            
        except Exception as e:
            logger.error(f"保存预处理数据失败: {str(e)}", exc_info=True)
    
    def _table_data_to_markdown(self, table_rows: List[List[str]]) -> str:
        """
        将表格数据转换为Markdown格式
        
        Args:
            table_rows: 表格行数据列表，每行是一个单元格文本列表
            
        Returns:
            Markdown格式的表格字符串
        """
        if not table_rows:
            return ""
        
        # 确定列数（使用最大列数）
        max_cols = max(len(row) for row in table_rows) if table_rows else 0
        if max_cols == 0:
            return ""
        
        # 规范化所有行，确保列数一致
        normalized_rows = []
        for row in table_rows:
            # 清理单元格内容
            cleaned_row = []
            for cell in row:
                # 移除多余空白
                cleaned_cell = ' '.join(str(cell).split())
                # 转义Markdown表格中的特殊字符（| 和换行符）
                cleaned_cell = cleaned_cell.replace('|', '\\|').replace('\n', ' ').replace('\r', '')
                cleaned_row.append(cleaned_cell)
            # 补齐列数
            normalized_row = cleaned_row + [''] * (max_cols - len(cleaned_row))
            normalized_rows.append(normalized_row[:max_cols])
        
        if not normalized_rows:
            return ""
        
        # 构建Markdown表格
        markdown_lines = []
        
        # 表头（第一行）
        if normalized_rows:
            header_row = normalized_rows[0]
            markdown_lines.append("| " + " | ".join(header_row) + " |")
            # 分隔行
            markdown_lines.append("| " + " | ".join(["---"] * max_cols) + " |")
            # 数据行
            for row in normalized_rows[1:]:
                markdown_lines.append("| " + " | ".join(row) + " |")
        
        return "\n".join(markdown_lines)

    def _get_table_anchor_paragraph_indices(self, doc: Document) -> Dict[int, int]:
        """
        将 doc.tables 中的每个表格映射到其在文档 body 中“紧邻之前”的段落索引。

        备注：
        - python-docx 的 table cell 段落不在 doc.paragraphs 中，因此不能用 cell.paragraphs 去反查 doc.paragraphs。
        - 这里按 body 的元素顺序遍历 (w:p / w:tbl)，遇到表格就记录当时最新的段落索引作为锚点。
        """
        try:
            para_el_to_idx = {para._element: idx for idx, para in enumerate(doc.paragraphs)}
            mapping: Dict[int, int] = {}
            last_para_idx: Optional[int] = None
            tbl_idx = -1

            for child in doc.element.body.iterchildren():
                tag = getattr(child, "tag", "")
                if tag.endswith("}p"):
                    last_para_idx = para_el_to_idx.get(child, last_para_idx)
                elif tag.endswith("}tbl"):
                    tbl_idx += 1
                    mapping[tbl_idx] = last_para_idx if last_para_idx is not None else 0

            return mapping
        except Exception as e:
            logger.debug(f"表格位置映射失败，回退到估算方法: {str(e)}")
            return {}
    
    def _convert_doc_to_structured_data(self, file_path: str, filename: str, expected_sections: Optional[List[str]] = None) -> Dict:
        """
        将 .doc 文件转换为结构化数据（简化版本，因为无法获得完整的文档结构）
        
        Args:
            file_path: .doc 文件路径
            filename: 文件名
            expected_sections: 期望的章节列表
        
        Returns:
            结构化数据字典
        """
        # 提取文本内容
        text = self.file_processor.extract_text_from_doc(file_path, start_from_page=1)
        lines = text.split('\n')
        
        paragraphs = []
        section_headers = []
        sections = {}
        
        current_section = None
        current_content = []
        
        # 章节标题的正则表达式模式
        section_patterns = [
            r'^\d+[\.、]\s*(.+)$',  # 1. 章节名 或 1、章节名
            r'^第[一二三四五六七八九十\d]+[章节部分]\s*(.+)$',  # 第一章 章节名
            r'^(.+)[：:]\s*$',  # 章节名：
        ]
        
        # 期望的章节关键词（用于匹配）
        expected_keywords = []
        if expected_sections:
            for section in expected_sections:
                # 提取关键词（去除标点符号）
                keywords = re.sub(r'[：:、，,。.（）()\s]', '', section)
                expected_keywords.append(keywords.lower())
        
        for idx, line in enumerate(lines):
            line = line.strip()
            if not line:
                continue
            
            # 检查是否是章节标题
            is_section_header = False
            section_name = None
            
            for pattern in section_patterns:
                match = re.match(pattern, line)
                if match:
                    potential_section = match.group(1).strip()
                    # 检查是否匹配期望的章节
                    if expected_sections:
                        for expected_section, keyword in zip(expected_sections, expected_keywords):
                            if keyword in potential_section.lower() or potential_section.lower() in keyword:
                                is_section_header = True
                                section_name = expected_section
                                break
                    else:
                        # 如果没有期望章节列表，使用原始标题
                        is_section_header = True
                        section_name = potential_section
                    break
            
            if is_section_header and section_name:
                # 保存之前的章节内容
                if current_section and current_content:
                    sections[current_section] = '\n'.join(current_content)
                
                # 开始新章节
                current_section = section_name
                current_content = []
                section_headers.append({
                    "section_name": section_name,
                    "index": idx,
                    "level": 1
                })
            else:
                # 添加到当前章节内容
                if current_section:
                    current_content.append(line)
                else:
                    # 如果还没有章节，添加到段落中
                    paragraphs.append({
                        "index": idx,
                        "text": line,
                        "is_empty": False
                    })
        
        # 保存最后一个章节
        if current_section and current_content:
            sections[current_section] = '\n'.join(current_content)
        
        return {
            "filename": filename,
            "total_paragraphs": len(paragraphs),
            "total_tables": 0,  # .doc 文件无法提取表格
            "paragraphs": paragraphs,
            "section_headers": section_headers,
            "sections": sections,
            "metadata": {
                "filename": filename
            }
        }

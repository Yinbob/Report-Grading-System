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
    
    def _extract_report_title_from_filename(self, filename: str) -> Optional[str]:
        """
        从文件名中提取报告题目

        Args:
            filename: 文件名

        Returns:
            报告题目，如果无法提取则返回空字符串
        """
        try:
            from app.core.metadata_extractor.extractor import MetadataExtractor
            extractor = MetadataExtractor()
            metadata = extractor.extract_from_filename(filename)
            return metadata.get('assignment_title', '')
        except Exception as e:
            logger.debug(f"使用规则提取报告标题失败: {str(e)}")
            return ''

    def _is_report_title_match(self, paragraph_text: str, report_title: str) -> bool:
        """
        检查段落文本是否包含报告题目（标准化匹配）

        Args:
            paragraph_text: 段落文本
            report_title: 报告题目

        Returns:
            是否匹配
        """
        if not report_title or not paragraph_text:
            return False

        def normalize_text(text: str) -> str:
            """标准化文本用于匹配（去除空格、标点）"""
            text = re.sub(r'\s+', '', text)
            text = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', text)
            return text.lower()

        normalized_title = normalize_text(report_title)
        normalized_text = normalize_text(paragraph_text)

        # 完全匹配
        if normalized_title in normalized_text:
            return True

        # 部分匹配（如果报告名称较长，尝试匹配一部分）
        if len(normalized_title) > 5:
            # 尝试匹配报告名称的前半部分或后半部分
            half_len = len(normalized_title) // 2
            title_part1 = normalized_title[:half_len]
            title_part2 = normalized_title[half_len:]

            if title_part1 in normalized_text or title_part2 in normalized_text:
                return True

        return False
        """
        从文件名中提取报告标题，使用规则提取

        Args:
            filename: 文件名

        Returns:
            报告标题，如果无法提取则返回空字符串
        """
        try:
            from app.core.metadata_extractor.extractor import MetadataExtractor
            extractor = MetadataExtractor()
            metadata = extractor.extract_from_filename(filename)
            return metadata.get('assignment_title', '')
        except Exception as e:
            logger.debug(f"使用规则提取报告标题失败: {str(e)}")
            return ''
    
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
    
    def _detect_section_level(self, text: str, expected_sections: Optional[List[str]] = None) -> Optional[int]:
        """
        检测章节层级（简化版本）- 主要用于区分主章节和子章节

        策略：
        - 主要通过文本长度和格式特征来判断层级
        - 对于匹配到期望章节的文本，优先认为是主要章节
        - 让LLM进行更精确的语义匹配和层级判断

        Args:
            text: 段落文本
            expected_sections: 期望章节列表（用于辅助判断）

        Returns:
            章节层级（1-5），如果不是章节标题则返回None
        """
        text = text.strip()
        if not text or len(text) > 150:
            return None

        # 基于期望章节的匹配度来判断重要性
        if expected_sections:
            def normalize_text(t: str) -> str:
                t = re.sub(r'\s+', '', t)
                t = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', t)
                return t.lower()

            normalized_text = normalize_text(text)

            # 检查是否匹配期望章节
            for expected in expected_sections:
                normalized_expected = normalize_text(expected)
                if (normalized_expected in normalized_text or
                    normalized_text in normalized_expected):
                    return 1  # 匹配期望章节，认为是主要章节

        # 基于文本特征的层级判断
        # 较短的文本通常是主要章节
        if len(text) <= 50:
            return 1

        # 包含编号模式的可能是章节标题
        if re.match(r'^\d+[\.、]', text) or re.match(r'^第[一二三四五六七八九十\d]+', text):
            return 1

        # 中等长度的文本，如果不以句子结尾，可能是章节标题
        if len(text) <= 80 and not text.endswith('。') and not text.endswith('.'):
            return 1

        return None
    
    def _is_section_header(self, para, format_info: Dict, expected_sections: Optional[List[str]] = None) -> bool:
        """
        判断段落是否可能是章节标题（基于期望章节名称的宽松匹配）
        使用从评分规则中获取的期望章节名称进行匹配，交给LLM进行智能匹配

        识别策略：
        1. 长度限制：较短文本（<100字符）
        2. 期望章节匹配：与评分规则中的章节名称进行宽松匹配
        3. 格式特征：特殊格式（加粗等）作为辅助判断
        4. 短文本特征：短文本且不以句子结尾

        Args:
            para: 段落对象
            format_info: 格式信息
            expected_sections: 期望章节列表（从评分规则中获取）

        Returns:
            是否可能是章节标题
        """
        text = para.text.strip()
        if not text:
            return False

        if len(text) > 100:
            return False

        # 如果没有期望章节列表，使用宽松的默认识别
        if not expected_sections:
            # 格式特征识别（加粗、短文本等）
            if format_info.get('bold', False) and len(text) <= 30:
                return True

            # 短文本且不以句子结尾的，可能认为是章节标题
            if len(text) <= 50 and not text.endswith('。') and not text.endswith('.'):
                return True

            return False

        # 基于期望章节名称进行宽松匹配
        def normalize_text(t: str) -> str:
            """标准化文本用于匹配"""
            t = re.sub(r'\s+', '', t)  # 去除空格
            t = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', t)  # 去除标点
            return t.lower()

        normalized_para_text = normalize_text(text)

        # 对每个期望章节进行匹配
        for expected_section in expected_sections:
            normalized_expected = normalize_text(expected_section)

            # 完全匹配
            if normalized_expected in normalized_para_text or normalized_para_text in normalized_expected:
                return True

            # 包含匹配（段落文本包含期望章节，或期望章节包含段落文本）
            # 关键词匹配：至少包含2个共同关键词
            para_keywords = set(re.findall(r'[\u4e00-\u9fa5]{2,}', normalized_para_text))
            expected_keywords = set(re.findall(r'[\u4e00-\u9fa5]{2,}', normalized_expected))
            common_keywords = para_keywords & expected_keywords
            if len(common_keywords) >= 2:
                return True

        # 如果期望章节匹配失败，仍然可以通过格式特征识别
        # 格式特征识别（加粗、短文本等）
        if format_info.get('bold', False) and len(text) <= 30:
            return True

        # 对于较短的无明确标识的文本，如果不以句子结尾，也认为是潜在章节标题
        if len(text) <= 50 and not text.endswith('。') and not text.endswith('.'):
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
        检测文档内容开始位置

        Args:
            doc: Word文档对象
            filename: 文件名
            start_from_page: 可选，从第几页开始（1-indexed），如果提供则优先使用此方法

        Returns:
            内容开始的段落索引（从0开始）
        """
        # 如果明确指定了 start_from_page，使用基于页数的估算方法
        if start_from_page is not None and start_from_page > 0:
            paragraphs_per_page = 20  # 每页约20个段落
            start_paragraph = (start_from_page - 1) * paragraphs_per_page
            return min(start_paragraph, len(doc.paragraphs))

        # 直接从文档开头开始处理
        return 0
    
    async def convert_to_structured_data(self, file_path: str, filename: str, start_from_page: Optional[int] = None, expected_sections: Optional[List[str]] = None) -> Dict:
        """
        将文档转换为结构化数据（支持 .doc 和 .docx）

        Args:
            file_path: 文档文件路径
            filename: 文件名
            start_from_page: 可选，从第几页开始（1-indexed）
            expected_sections: 期望的章节列表（从评分规则中获取），如果为None则使用默认列表

        Returns:
            结构化数据字典
        """
        # 支持 .doc 和 .docx 文件，自动转换
        doc = self.file_processor.read_document(file_path)

        paragraphs = []
        section_headers = []

        metadata = {
            "filename": filename,
            "total_paragraphs": len(doc.paragraphs),
            "total_tables": len(doc.tables)
        }

        # 在基本信息提取之后，进行文档模板要求过滤
        # 找到"评阅人签字"，这是模板格式要求的最后一个词
        # 然后在"评阅人签字"之后查找报告题目，作为真正的正文开始位置
        template_end_idx = None
        content_start_idx = None

        # 第一步：找到评阅人签字位置
        for idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if "评阅人签字" in text:
                template_end_idx = idx
                break

        # 第二步：如果找到了评阅人签字，根据文件名中提取的报告题目查找正文开始位置
        if template_end_idx is not None:
            # 从文件名中提取报告题目
            report_title = self._extract_report_title_from_filename(filename)

            if report_title and report_title.strip():
                # 从评阅人签字之后开始查找匹配的报告题目内容（限制搜索范围，避免搜索整个文档）
                search_start = template_end_idx + 1
                search_limit = min(search_start + 50, len(doc.paragraphs))  # 最多搜索50个段落

                for idx in range(search_start, search_limit):
                    para = doc.paragraphs[idx]
                    text = para.text.strip()

                    # 检查段落文本是否包含报告题目（标准化匹配）
                    if self._is_report_title_match(text, report_title):
                        content_start_idx = idx
                        logger.info(f"找到正文开始位置：报告题目 '{report_title}' 在段落 {idx}")
                        break

                # 如果没找到匹配的报告题目，使用评阅人签字之后作为正文开始
                if content_start_idx is None:
                    content_start_idx = template_end_idx
                    logger.info(f"未找到匹配的报告题目 '{report_title}'，使用评阅人签字之后(段落 {content_start_idx})作为正文开始位置")
            else:
                # 如果文件名中没有提取到报告题目，直接使用评阅人签字之后
                content_start_idx = template_end_idx
                logger.info(f"文件名中未提取到报告题目，使用评阅人签字之后(段落 {content_start_idx})作为正文开始位置")
        else:
            logger.warning("未找到'评阅人签字'标记，将从文档开头开始处理")
            content_start_idx = 0

        # 预先计算每个表格在文档中对应的"锚点段落索引"
        # 说明：python-docx 的 cell.paragraphs 不属于 doc.paragraphs，直接对比 _element 通常会失败
        # 因此这里用 document body 的元素顺序（p / tbl）来把每个 tbl 映射到它前一个段落索引
        table_anchor_map = self._get_table_anchor_paragraph_indices(doc)
        
        # 提取表格数据（在模板过滤之后，只提取正文区域的表格）
        tables_data = []
        used_positions = set()  # 跟踪已使用的位置，避免冲突

        for table_idx, table in enumerate(doc.tables):
            # 确定表格位置（改进的位置计算逻辑）
            table_paragraph_index = self._calculate_table_position(
                table_idx, table_anchor_map, doc.paragraphs, content_start_idx, used_positions
            )

            # 过滤：跳过模板区域的表格（正文开始之前的表格）
            if content_start_idx is not None and table_paragraph_index <= content_start_idx:
                continue

            table_info = {
                "index": table_idx,
                "paragraph_index": table_paragraph_index,  # 表格在文档中的位置索引
                "element_type": "table",  # 明确标识为表格元素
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
        
        # 继续处理：为章节提取准备完整的段落信息（包含格式）
        paragraphs_with_format = []
        section_headers = []
        
        for idx, para in enumerate(doc.paragraphs):
            # 跳过模板格式要求部分（正文开始之前的所有内容）
            if content_start_idx is not None and idx <= content_start_idx:
                continue

            text = para.text.strip()

            # 提取格式信息
            format_info = self._extract_paragraph_format(para)
            is_section_header = self._is_section_header(para, format_info, expected_sections)
            
            paragraph_data = {
                "index": idx,
                "text": text,
                "is_empty": not text,
                "element_type": "paragraph",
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
        
        # 保存预处理后的数据为Word格式（用于调试）
        filter_info = {
            "template_end_idx": template_end_idx,
            "content_start_idx": content_start_idx,
            "filtered_count": (content_start_idx + 1) if content_start_idx is not None else 0
        }
        self._save_preprocessed_data_as_word_simple(paragraphs_with_format, tables_data, filter_info, file_path, filename)

        # 构建统一的文档元素序列（按位置排序）
        document_elements = self._build_document_elements_sequence(paragraphs_with_format, tables_data)

        # 重构的章节提取逻辑：识别所有可能的章节标题，但更智能地处理内容归属
        # 放宽章节识别条件，让LLM进行最终筛选
        sections = {}
        current_section = None  # 当前章节 (section_name, start_idx, content_indices, level)
        section_candidates = []  # 存储所有识别到的章节候选

        for para_data in paragraphs_with_format:
            idx = para_data["index"]

            if para_data["is_section_header"]:
                section_name = para_data["section_name"]

                if not section_name:
                    continue

                # 检测章节层级
                level = self._detect_section_level(para_data["text"], expected_sections)
                if level is None:
                    level = 1  # 默认层级

                # 记录章节候选（不再严格按照层级划分）
                section_candidates.append({
                    "name": section_name,
                    "index": idx,
                    "level": level,
                    "text": para_data["text"]
                })

                # 如果之前有章节，先保存它
                if current_section is not None:
                    prev_name, prev_start_idx, prev_content_indices, prev_level = current_section
                    sections[prev_name] = {
                        "start_index": prev_start_idx,
                        "end_index": idx - 1,
                        "paragraph_indices": prev_content_indices.copy(),
                        "content": None,
                        "section_name": prev_name,
                        "level": prev_level
                    }

                # 开始新章节（所有被识别为章节标题的都作为独立章节）
                current_section = (section_name, idx, [], level)
                # 这些章节标题本身也会被添加到当前一级章节的内容中
            else:
                # 非章节标题段落，归属到当前章节
                if current_section and para_data["text"]:
                    # 检查是否是有效内容（非空且不是纯标点）
                    text = para_data["text"].strip()
                    if text and len(text) > 0:
                        # 添加到当前章节的内容
                        current_section[2].append(idx)

        # 处理最后一个章节
        if current_section is not None:
            section_name, start_idx, content_indices, level = current_section
            # 使用最后一个段落的原始索引（不是过滤后列表的索引）
            last_end_idx = paragraphs_with_format[-1]["index"] if paragraphs_with_format else start_idx
            sections[section_name] = {
                "start_index": start_idx,
                "end_index": last_end_idx,
                "paragraph_indices": content_indices.copy(),
                "content": None,
                "section_name": section_name,
                "level": level
            }

        # 继续处理表格数据...
        
        # 改进的表格位置计算（在过滤之后提取表格数据）
        tables = []
        for table_idx, table in enumerate(doc.tables):
            # 确定表格位置（优先使用 body 顺序映射，失败时回退估算）
            table_paragraph_index = table_anchor_map.get(table_idx)
            if table_paragraph_index is None:
                table_paragraph_index = min(table_idx * 10, len(doc.paragraphs) - 1)

            # 过滤：跳过模板区域的表格（正文开始之前的表格）
            if content_start_idx is not None and table_paragraph_index <= content_start_idx:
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
                    level = self._detect_section_level(para_data.get("text", ""), expected_sections)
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
                        next_level = self._detect_section_level(para_data.get("text", ""), expected_sections)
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
            "tables": tables,
            "document_elements": document_elements,  # 统一的文档元素序列（按位置排序）
            "section_candidates": section_candidates  # 章节候选列表，供LLM筛选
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
            template_end = filter_info.get("template_end_idx")
            content_start = filter_info.get("content_start_idx")
            if content_start is not None:
                if template_end != content_start:
                    info_para.add_run(f'\n过滤范围: 找到评阅人签字(段落{template_end})，正文从报告题目开始(段落{content_start})，共过滤 {filter_info["filtered_count"]} 个段落')
                else:
                    info_para.add_run(f'\n过滤范围: 找到评阅人签字(段落{template_end})但未找到报告题目，从评阅人签字之后开始，共过滤 {filter_info["filtered_count"]} 个段落')
            else:
                info_para.add_run(f'\n过滤范围: 未找到评阅人签字标记')
            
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
    

    def _build_document_elements_sequence(self, paragraphs_with_format: List[Dict], tables_data: List[Dict]) -> List[Dict]:
        """
        构建统一的文档元素序列（按位置排序）

        Args:
            paragraphs_with_format: 段落数据（包含格式信息）
            tables_data: 表格数据

        Returns:
            按位置排序的文档元素序列，每个元素包含类型和位置信息
        """
        document_elements = []

        # 添加段落元素
        for para_data in paragraphs_with_format:
            element = {
                "type": "paragraph",
                "position": para_data["index"],
                "data": para_data
            }
            document_elements.append(element)

        # 添加表格元素
        for table_data in tables_data:
            element = {
                "type": "table",
                "position": table_data["paragraph_index"],
                "data": table_data
            }
            document_elements.append(element)

        # 按位置排序
        document_elements.sort(key=lambda x: x["position"])

        # 验证位置唯一性（调试用）
        self._validate_element_positions(document_elements)

        return document_elements

    def _calculate_table_position(self, table_idx: int, table_anchor_map: Dict[int, int],
                                 paragraphs, content_start_idx: Optional[int],
                                 used_positions: set) -> int:
        """
        智能计算表格位置，避免与其他元素位置冲突

        Args:
            table_idx: 表格索引
            table_anchor_map: 表格到段落的锚点映射
            paragraphs: 文档段落列表
            template_end_idx: 模板结束位置
            used_positions: 已使用的位置集合

        Returns:
            计算出的表格位置索引
        """
        # 1. 优先使用精确的锚点映射
        if table_idx in table_anchor_map:
            candidate_pos = table_anchor_map[table_idx]
            # 确保位置在有效范围内且不冲突
            max_pos = len(paragraphs) - 1
            candidate_pos = min(candidate_pos, max_pos)

            # 如果位置已被使用，尝试找邻近位置
            if candidate_pos not in used_positions:
                used_positions.add(candidate_pos)
                return candidate_pos

        # 2. 智能估算位置（基于表格索引和文档结构）
        # 计算基础位置：考虑模板过滤后的实际起始位置
        base_offset = (content_start_idx + 1) if content_start_idx is not None else 0
        estimated_pos = base_offset + (table_idx + 1) * 3  # 每个表格间隔3个段落

        # 3. 确保位置不冲突且在有效范围内
        max_pos = len(paragraphs) - 1
        candidate_pos = min(estimated_pos, max_pos)

        # 如果位置冲突，寻找下一个可用位置
        original_pos = candidate_pos
        while candidate_pos in used_positions:
            candidate_pos += 1
            # 防止无限循环
            if candidate_pos > max_pos + 10:  # 允许稍微超出段落范围
                candidate_pos = original_pos  # 回退到原始位置
                break

        used_positions.add(candidate_pos)
        return candidate_pos

    def _validate_element_positions(self, document_elements: List[Dict]) -> None:
        """
        验证文档元素位置的唯一性，记录警告但不中断执行

        Args:
            document_elements: 文档元素列表（已排序）
        """
        positions = []
        duplicates = []

        for i, element in enumerate(document_elements):
            pos = element["position"]
            if pos in positions:
                duplicates.append(f"{element['type']} at position {pos} (index {i})")
            positions.append(pos)

        if duplicates:
            logger.warning(f"发现位置重复的文档元素: {', '.join(duplicates)}")
            logger.warning("这可能导致内容提取顺序异常，但不会中断处理流程")
        else:
            logger.debug(f"文档元素位置验证通过，共 {len(document_elements)} 个元素")

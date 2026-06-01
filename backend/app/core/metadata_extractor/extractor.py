"""
Extract metadata from documents
"""
import os
import re
import json
from typing import Dict, Optional, List
from docx import Document
from app.core.file_processor.processor import FileProcessor
from app.utils.logger import get_logger

logger = get_logger("metadata_extractor")


class MetadataExtractor:
    """Extract metadata from documents"""

    def __init__(self):
        self.file_processor = FileProcessor()
        # 缓存已提取的文件名元数据，避免重复调用
        self._filename_cache = {}
    
    def extract_from_filename(self, filename: str) -> Dict:
        """
        从文件名提取元数据，使用规则提取

        文件名格式：课程名[分隔符]学号[分隔符]姓名[分隔符]报告题目
        分隔符可以是：-、_、空格，或者连着（无分隔符）

        Args:
            filename: 文件名或含相对路径（如文件夹上传时的「子目录/文件名.docx」）；解析时只取最后一段，避免把文件夹名拼进课程名等字段。

        Returns:
            包含元数据的字典
        """
        if not filename:
            return {}
        name_for_rules = os.path.basename(str(filename).strip().replace("\\", "/"))
        if not name_for_rules or name_for_rules in (".", ".."):
            return {}

        # 检查缓存（仍用调用方传入的完整字符串作 key，避免同 basename 不同路径误共用缓存）
        if filename in self._filename_cache:
            logger.debug(f"使用缓存的文件名元数据: {filename}")
            return self._filename_cache[filename]

        # 提取元数据（仅对最后一段文件名做规则解析）
        try:
            result = self._extract_with_rules(name_for_rules)
            # 缓存结果
            self._filename_cache[filename] = result
            return result
        except Exception as e:
            logger.warning(f"使用规则提取文件名信息失败: {str(e)}")
            # 缓存失败结果，避免重复失败
            failed_result = {}
            self._filename_cache[filename] = failed_result
            return failed_result
    
    def _extract_with_rules(self, filename: str) -> Dict:
        """
        使用规则从文件名提取元数据

        文件名格式分析：
        - 尝试按分隔符(-、_、空格)分割
        - 如果没有分隔符，尝试按模式匹配
        - 学号通常是纯数字，长度在8-15位之间
        - 课程名和报告题目通常包含中文字符
        - 学生姓名通常是2-4个中文字符
        
        Args:
            filename: 文件名（不含扩展名）
        
        Returns:
            包含元数据的字典
        """
        try:
            # 去除文件扩展名
            if '.' in filename:
                filename = filename.rsplit('.', 1)[0]

            result = {
                'course_name': '',
                'student_id': '',
                'student_name': '',
                'assignment_title': ''
            }

            # 尝试按分隔符分割
            parts = []
            if '-' in filename:
                parts = filename.split('-')
            elif '_' in filename:
                parts = filename.split('_')
            elif ' ' in filename:
                parts = filename.split(' ')
            else:
                # 没有明显分隔符，尝试智能分割
                parts = self._smart_split_filename(filename)

            if len(parts) >= 4:
                # 假设格式：课程名-学号-姓名-报告题目
                result['course_name'] = parts[0].strip()
                result['student_id'] = self._extract_student_id(parts[1].strip())
                result['student_name'] = parts[2].strip()
                result['assignment_title'] = '-'.join(parts[3:]).strip() if len(parts) > 3 else parts[3].strip()
            elif len(parts) == 3:
                # 可能是：课程名-学号-姓名+报告题目 或者 课程名+学号-姓名-报告题目
                # 尝试识别学号
                for i, part in enumerate(parts):
                    student_id = self._extract_student_id(part.strip())
                    if student_id:
                        if i == 0:
                            # 学号在前：学号-姓名-课程名+报告题目
                            result['student_id'] = student_id
                            result['student_name'] = parts[1].strip() if len(parts) > 1 else None
                            result['course_name'] = parts[2].strip() if len(parts) > 2 else None
                        elif i == 1:
                            # 课程名-学号-姓名+报告题目
                            result['course_name'] = parts[0].strip()
                            result['student_id'] = student_id
                            result['student_name'] = parts[2].strip() if len(parts) > 2 else None
                        break
                else:
                    # 没有找到学号，按默认顺序分配
                    result['course_name'] = parts[0].strip()
                    result['student_name'] = parts[1].strip()
                    result['assignment_title'] = parts[2].strip()
            elif len(parts) == 2:
                # 可能是：课程名-学号+姓名 或者 姓名-报告题目
                first_part = parts[0].strip()
                second_part = parts[1].strip()

                # 检查是否包含学号
                student_id = self._extract_student_id(first_part) or self._extract_student_id(second_part)
                if student_id:
                    if self._extract_student_id(first_part):
                        result['student_id'] = student_id
                        result['student_name'] = second_part
                    else:
                        result['student_name'] = first_part
                        result['student_id'] = student_id
                else:
                    # 没有学号，可能是课程名-报告题目
                    result['course_name'] = first_part
                    result['assignment_title'] = second_part
            else:
                # 只有一个部分，尝试从中提取信息
                single_part = parts[0] if parts else filename
                student_id = self._extract_student_id(single_part)
                if student_id:
                    result['student_id'] = student_id
                    # 移除学号后剩下的可能是姓名或课程名
                    remaining = single_part.replace(student_id, '').strip()
                    if remaining:
                        result['student_name'] = remaining
                else:
                    # 可能是课程名+报告题目连在一起
                    result['course_name'] = single_part

            # 清理和验证结果
            for key in result:
                if result[key]:
                    result[key] = result[key].strip()
                    if not result[key]:
                        result[key] = ''

            # 验证学号格式
            if result['student_id'] and not self._is_valid_student_id(result['student_id']):
                logger.warning(f"提取的学号格式不正确: {result['student_id']}")
                result['student_id'] = ''

            logger.debug(f"文件名规则提取成功: {result}")
            return result

        except Exception as e:
            logger.error(f"文件名规则提取过程中发生错误: {str(e)}")
            return {}
            
    def _smart_split_filename(self, filename: str) -> list:
        """
        智能分割没有明显分隔符的文件名

        Args:
            filename: 文件名

        Returns:
            分割后的部分列表
        """
        # 尝试找到数字序列（可能是学号）
        import re

        # 匹配8-15位连续数字
        number_pattern = r'\d{8,15}'
        match = re.search(number_pattern, filename)

        if match:
            student_id = match.group()
            start_pos = match.start()
            end_pos = match.end()

            # 分割为三部分：前、学号、后
            prefix = filename[:start_pos].strip()
            suffix = filename[end_pos:].strip()

            parts = []
            if prefix:
                parts.append(prefix)
            parts.append(student_id)
            if suffix:
                # 尝试进一步分割后缀（姓名+题目）
                # 通常姓名是2-4个中文字符，然后是题目
                suffix_parts = self._split_name_and_title(suffix)
                parts.extend(suffix_parts)

            return parts

        # 如果没有找到数字序列，返回整个文件名作为一个部分
        return [filename]

    def _split_name_and_title(self, text: str) -> list:
        """
        将姓名和题目分离

        Args:
            text: 包含姓名和题目的文本

        Returns:
            [姓名, 题目] 列表
        """
        # 姓名通常是2-4个中文字符，后面跟着题目
        # 常见的姓名长度：2-4个字符
        import re

        text = text.strip()
        if not text:
            return []

        # 尝试不同的姓名长度，从最常见的开始尝试
        for name_len in [3, 4, 2]:  # 优先尝试3个字符（最常见）
            if len(text) >= name_len:
                potential_name = text[:name_len]
                # 检查是否都是中文字符
                if all('\u4e00' <= c <= '\u9fff' for c in potential_name):
                    remaining = text[name_len:].strip()
                    if remaining:
                        return [potential_name, remaining]
                else:
                        return [potential_name]

        # 如果没找到合适的姓名分割，返回整个文本
        return [text]

    def _extract_student_id(self, text: str) -> str:
        """
        从文本中提取学号
        
        Args:
            text: 待提取的文本
            
        Returns:
            学号字符串，如果未找到返回None
        """
        import re

        # 匹配8-15位连续数字
        patterns = [
            r'\d{8,15}',  # 纯数字
            r'(\d{8,15})\D*$',  # 数字后可能跟其他字符
        ]

        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(1) if len(match.groups()) > 0 else match.group(0)

        return ''

    def _is_valid_student_id(self, student_id: str) -> bool:
        """
        验证学号格式是否有效

        Args:
            student_id: 学号字符串

        Returns:
            是否有效
        """
        if not student_id:
            return False

        # 学号应该主要是数字
        if not student_id.replace('-', '').replace('_', '').isdigit():
            return False

        # 长度应该在8-15位之间
        clean_id = student_id.replace('-', '').replace('_', '')
        return 8 <= len(clean_id) <= 15

    
    def _find_report_title_in_document_content(self, all_paragraphs: List[Dict]) -> Optional[str]:
        """
        在文档内容中搜索报告题目关键词，找到报告题目

        Args:
            all_paragraphs: 所有段落列表

        Returns:
            找到的报告题目，如果没找到返回None
        """
        # 报告题目关键词列表
        title_keywords = [
            "论文题目",
            "作业题目",
            "报告题目",
            "实验题目",
            "课程设计题目",
            "毕业论文题目",
            "论文标题",
            "作业标题",
            "报告标题",
            "题目：",
            "标题：",
            "题目:",
            "标题:"
        ]

        # 在前80段落中搜索关键词
        search_limit = min(80, len(all_paragraphs))

        for i in range(search_limit):
            para = all_paragraphs[i]
            text = para['text'].strip()

            for keyword in title_keywords:
                if keyword in text:
                    # 找到关键词，提取后面的内容作为报告题目
                    title_start = text.find(keyword) + len(keyword)
                    title_content = text[title_start:].strip()

                    # 如果当前段落没有足够内容，尝试下一段
                    if not title_content and i + 1 < len(all_paragraphs):
                        next_para = all_paragraphs[i + 1]
                        title_content = next_para['text'].strip()

                    # 清理标题内容（去除常见的分隔符和多余空格）
                    if title_content:
                        # 去除开头的标点符号
                        title_content = re.sub(r'^[:：\s]+', '', title_content)
                        # 去除结尾的换行符和多余空格
                        title_content = title_content.split('\n')[0].strip()

                        if title_content:
                            logger.info(f"从文档中找到报告题目: '{title_content}' (关键词: '{keyword}')")
                            return title_content

        logger.info("在文档中未找到报告题目关键词")
        return ''

    def _find_report_title_in_paragraph(self, paragraph_text: str, report_title: str) -> bool:
        """
        检查段落文本是否包含报告题目

        Args:
            paragraph_text: 段落文本
            report_title: 报告题目

        Returns:
            是否包含报告题目
        """
        if not report_title or not paragraph_text:
            return False

        def normalize_text(text: str) -> str:
            """标准化文本用于匹配（去除空格、标点）"""
            text = re.sub(r'\s+', '', text)
            text = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', text)
            return text

        normalized_title = normalize_text(report_title)
        normalized_text = normalize_text(paragraph_text)

        # 完全匹配
        if report_title in paragraph_text:
            return True

        # 标准化后匹配
        if normalized_title in normalized_text or normalized_text in normalized_title:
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

    def _find_report_title_in_document(self, doc: Document, report_title: str) -> Optional[int]:
        """
        在文档中查找报告名称，返回找到的段落索引
        
        Args:
            doc: Word文档对象
            report_title: 报告名称
            
        Returns:
            找到报告名称的段落索引（从0开始），如果未找到返回None
        """
        # 尝试多种匹配方式
        # 1. 完全匹配
        # 2. 去除空格和标点后匹配
        # 3. 部分匹配（报告名称的一部分）
        
        def normalize_text(text: str) -> str:
            """标准化文本用于匹配（去除空格、标点）"""
            text = re.sub(r'\s+', '', text)
            text = re.sub(r'[：:、，,。.（）()【】\[\]《》]', '', text)
            return text
        
        normalized_title = normalize_text(report_title)
        
        # 遍历所有段落查找
        for idx, para in enumerate(doc.paragraphs):
            text = para.text.strip()
            if not text:
                continue
            
            # 完全匹配
            if report_title in text:
                return idx
            
            # 标准化后匹配
            normalized_text = normalize_text(text)
            if normalized_title in normalized_text or normalized_text in normalized_title:
                return idx
            
            # 部分匹配（如果报告名称较长，尝试匹配一部分）
            if len(normalized_title) > 5:
                # 尝试匹配报告名称的前半部分或后半部分
                half_len = len(normalized_title) // 2
                title_part1 = normalized_title[:half_len]
                title_part2 = normalized_title[half_len:]
                
                if title_part1 in normalized_text or title_part2 in normalized_text:
                    return idx
        
        return ''
    
    
    async def extract_sections(
        self,
        file_path: str,
        expected_sections: Optional[List[str]] = None,
        start_from_page: int = 1,
        filename: Optional[str] = None,
        process_images: bool = True,
        outline_only: bool = False,
    ) -> Dict[str, str]:
        """
        从结构化数据中提取章节（直接使用已提取的结构化数据，不再重复遍历段落）
        支持图片提取和视觉大模型处理
        
        Args:
            file_path: Path to the document file
            expected_sections: Optional list of expected section names (from grading rules).
                             These are the actual section names from rules, used for matching.
                             Can be in Chinese, English, or mixed.
            start_from_page: Start extracting from this page (1-indexed). 
                           Uses estimation method: approximately 20 paragraphs per page.
                           If filename is provided and report title is found, this parameter is ignored.
            filename: Optional filename to extract report title for locating content start.
            process_images: Whether to process images using vision model (default: True)
            outline_only: True 时仅识别章节标题与边界，各节正文为空，供先匹配再截取。
        
        Returns:
            Dictionary mapping section names (as found in document) to their content
        """
        # 使用DocumentStructureConverter获取结构化数据
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        structure_converter = DocumentStructureConverter()
        structured_data = await structure_converter.convert_to_structured_data(
            file_path,
            filename or "",
            expected_sections=expected_sections,
            fill_section_text=not outline_only,
        )
        
        # 从结构化数据中获取章节信息
        sections_data = structured_data.get("sections", {})
        section_headers = structured_data.get("section_headers", [])
        
        # 如果没有章节，返回空字典
        if not sections_data:
            logger.warning("结构化数据中未找到任何章节")
            return {}

        if outline_only:
            result_outline = {name: "" for name in sections_data.keys()}
            if result_outline:
                logger.info(
                    f"提取到 {len(result_outline)} 个章节（仅标题轮廓，正文在章节匹配后按文档元素序列截取）"
                )
            return result_outline
        
        # 构建期望章节的映射表
        expected_section_map = {}
        if expected_sections:
            for section_name in expected_sections:
                normalized_key = section_name.lower().strip()
                expected_section_map[normalized_key] = section_name
                cleaned = section_name.strip('：:、，,。. ').lower()
                if cleaned != normalized_key:
                    expected_section_map[cleaned] = section_name
        
        def calculate_similarity(text1: str, text2: str) -> float:
            """计算两个文本的相似度（0.0 到 1.0）"""
            def normalize_for_similarity(t: str) -> str:
                t = re.sub(r'\s+', '', t)
                t = re.sub(r'[：:、，,。.（）()]', '', t)
                return t.lower()
            
            set1 = set(normalize_for_similarity(text1))
            set2 = set(normalize_for_similarity(text2))
            
            if not set1 or not set2:
                return 0.0
            
            intersection = len(set1 & set2)
            union = len(set1 | set2)
            
            return intersection / union if union > 0 else 0.0
        
        def match_section_name(section_name: str) -> Optional[str]:
            """匹配章节名，返回期望的章节名（如果匹配）"""
            if not expected_sections:
                return section_name
            
            normalized = section_name.lower().strip()
            
            # 策略1: 精确匹配
            if normalized in expected_section_map:
                return expected_section_map[normalized]
            
            # 策略2: 包含匹配
            for expected_key, expected_name in expected_section_map.items():
                if expected_key in normalized or normalized in expected_key:
                    return expected_name
            
            # 策略3: 相似度匹配
            best_match = None
            best_similarity = 0.0
            for expected_key, expected_name in expected_section_map.items():
                similarity = calculate_similarity(section_name, expected_name)
                if similarity > best_similarity and similarity >= 0.6:
                    best_similarity = similarity
                    best_match = expected_name
            
            return best_match
        
        # 从结构化数据中提取章节内容
        result_sections = {}
        
        for section_name, section_info in sections_data.items():
            # 只处理字典格式的数据（.docx格式）
            if not isinstance(section_info, dict):
                # 如果不是字典，跳过
                logger.warning(f"章节 '{section_name}' 的数据格式不正确: {type(section_info)}")
                continue
            
            # 保持原始章节名称，不进行匹配替换
            matched_section_name = section_name
            
            # 获取章节内容
            content = section_info.get("content", "")
            
            # 如果内容为空，尝试从段落索引中提取
            if not content or not content.strip():
                paragraphs = structured_data.get("paragraphs", [])
                para_indices = section_info.get("paragraph_indices", [])
                content_parts = []
                for para_idx in para_indices:
                    if para_idx < len(paragraphs):
                        para_text = paragraphs[para_idx].get("text", "")
                        if para_text:
                            content_parts.append(para_text)
                content = '\n'.join(content_parts)
            
            # 如果内容仍然为空，检查是否有表格内容
            # 表格内容应该已经在structure_converter中设置到section_info["content"]中
            # 但如果还是为空，尝试从structured_data中的tables直接提取
            if not content or not content.strip():
                tables_data = structured_data.get("tables", [])
                start_idx = section_info.get("start_index", 0)
                end_idx = section_info.get("end_index", 0)
                
                section_tables = []
                for table_data in tables_data:
                    table_pos = table_data.get("paragraph_index", 0)
                    # 严格检查表格是否在章节范围内（不包括标题）
                    # 只搜索章节标题之后到下一个章节标题之前
                    # 注意：表格可能紧跟在章节标题后，锚点段落索引可能等于 start_idx
                    if start_idx <= table_pos <= end_idx:
                        table_rows = table_data.get("data", [])
                        if table_rows:
                            # 转换为Markdown格式
                            from app.core.document_structure.structure_converter import DocumentStructureConverter
                            converter = DocumentStructureConverter()
                            table_markdown = converter._table_data_to_markdown(table_rows)
                            if table_markdown.strip():
                                section_tables.append(table_markdown)
                
                if section_tables:
                    content = '\n\n'.join(section_tables)
            
            # 处理图片（如果启用）
            if process_images and content and content.strip():
                content = await self._process_section_images(
                    file_path, 
                    matched_section_name, 
                    content,
                    section_info
                )
            
            # 章节"识别到了"就算提取到：即使内容为空也保留 key，方便前端/调试区分"未识别"与"识别但无内容"
            if content and content.strip():
                result_sections[matched_section_name] = content
            else:
                result_sections[matched_section_name] = ""
        
        if result_sections:
            logger.info(f"提取到 {len(result_sections)} 个章节")
        
        return result_sections
    
    async def extract_all_metadata(
        self,
        file_path: str,
        filename: str,
        expected_sections: Optional[List[str]] = None,
        start_from_page: int = 1,
        process_images: bool = True,
        section_outline_only: bool = False,
    ) -> Dict:
        """
        Extract all metadata from file
        
        Args:
            file_path: Path to the document file
            filename: Name of the file
            expected_sections: Optional list of expected section names (from grading rules)
            start_from_page: Start extracting from this page (1-indexed). 
                           Since python-docx doesn't support page numbers directly,
                           we approximate using paragraph count (20 paragraphs per page).
            process_images: Whether to process images using vision model (default: True)
            section_outline_only: True 时 sections 仅含章节名与空正文（自动批改路径：先匹配再截取正文）
        
        Returns:
            Dictionary containing all extracted metadata
        """
        metadata = {
            'filename': filename,
            'sections': {},
            'word_count': 0,
            'page_count': 0,
        }
        
        # Extract from filename only
        filename_metadata = self.extract_from_filename(filename)
        metadata.update(filename_metadata)
        
        # Extract sections (with expected sections for better matching)
        sections = await self.extract_sections(
            file_path,
            expected_sections=expected_sections,
            start_from_page=start_from_page,
            filename=filename,
            process_images=process_images,
            outline_only=section_outline_only,
        )
        metadata['sections'] = sections
        
        # Calculate word count (only from content starting from specified page)
        # 使用统一接口提取文本
        full_text = self.file_processor.extract_text_from_document(file_path, start_from_page=start_from_page)
        metadata['word_count'] = len(full_text.split())
        
        # Estimate page count (rough estimate: 500 words per page)
        metadata['page_count'] = max(1, metadata['word_count'] // 500)
        
        return metadata
    
    def to_json(self, metadata: Dict) -> str:
        """Convert metadata to JSON string"""
        return json.dumps(metadata, ensure_ascii=False, indent=2)
    
    async def extract_full_structure(
        self, 
        file_path: str, 
        filename: str, 
        expected_sections: Optional[List[str]] = None,
        start_from_page: int = 1,
    ) -> Dict:
        """
        提取完整的文档结构（使用DocumentStructureConverter）
        
        Args:
            file_path: 文档文件路径
            filename: 文件名
            expected_sections: 期望的章节列表
            start_from_page: 从第几页开始处理
        
        Returns:
            完整的结构化数据字典
        """
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        converter = DocumentStructureConverter()
        return await converter.convert_to_structured_data(
            file_path=file_path,
            filename=filename,
            expected_sections=expected_sections,
            start_from_page=start_from_page
        )
    
    async def _process_section_images(self, file_path: str, section_name: str, content: str, section_info: Dict) -> str:
        """
        处理章节中的图片：提取图片并使用视觉大模型生成描述，然后融合到内容中
        
        Args:
            file_path: 文档文件路径
            section_name: 章节名称
            content: 章节文本内容
            section_info: 章节信息字典
            
        Returns:
            融合了图片描述的内容
        """
        try:
            from app.core.document_structure.image_extractor import ImageExtractor
            from app.core.vision.vision_client import VisionClient
            from app.config import settings
            from app.models.llm_config import UserLLMConfig
            from app.database import SessionLocal
            
            # 提取图片
            # 使用文件路径的hash作为document_id
            import hashlib
            document_id = hashlib.md5(file_path.encode()).hexdigest()[:16]
            # 使用配置的assets存储目录
            image_extractor = ImageExtractor(base_storage_path=settings.ASSETS_STORAGE_DIR)
            images = image_extractor.extract_images_from_file(file_path, document_id)
            
            if not images:
                return content
            
            # 获取章节的段落范围
            start_idx = section_info.get("start_index", 0)
            end_idx = section_info.get("end_index", 0)
            
            # 筛选属于当前章节的图片
            section_images = []
            for img in images:
                img_para_idx = img.get("position", {}).get("paragraph_index", 0)
                if start_idx <= img_para_idx <= end_idx:
                    section_images.append(img)
            
            if not section_images:
                return content
            
            # 初始化视觉大模型客户端
            # 尝试从数据库获取用户配置
            vision_client = None
            try:
                db = SessionLocal()
                # 这里需要用户ID，暂时使用默认配置
                # 在实际使用中，应该从上下文获取用户ID
                llm_config = db.query(UserLLMConfig).filter(
                    UserLLMConfig.is_active == True
                ).first()
                
                if llm_config:
                    # 使用用户配置的模型（如果模型名称包含视觉相关关键词，则使用；否则使用默认的视觉模型）
                    # 支持的视觉模型：gpt-4-vision, gpt-4o, gpt-4-turbo, GLM-4V, GLM-4.6V-flash, qwen-vl, qwen-plus-vl等
                    user_model = llm_config.model or ''
                    vision_model = user_model
                    
                    # 检查模型是否支持视觉功能
                    vision_keywords = ['vision', 'vl', 'visual', '4v', '4.6v', 'gpt-4o', 'gpt-4-turbo']
                    if not any(keyword.lower() in user_model.lower() for keyword in vision_keywords):
                        # 如果用户配置的模型不支持视觉，使用默认的视觉模型
                        vision_model = 'gpt-4-vision-preview'
                    
                    vision_client = VisionClient(
                        api_key=llm_config.api_key,
                        api_base=llm_config.api_base,
                        model=vision_model,
                        timeout=llm_config.timeout
                    )
                else:
                    vision_client = VisionClient()
                db.close()
            except Exception as e:
                logger.warning(f"初始化视觉客户端失败: {str(e)}，使用默认配置", exc_info=True)
                vision_client = VisionClient()
            
            # 处理每张图片
            image_descriptions = []
            for img in section_images:
                storage_path = img.get("storage_path")
                if not storage_path:
                    continue
                
                # 构建完整路径
                from pathlib import Path
                # storage_path是相对于base_storage_path的路径
                base_path = Path(settings.ASSETS_STORAGE_DIR)
                image_path = base_path / storage_path
                
                if not image_path.exists():
                    logger.warning(f"图片文件不存在: {image_path}")
                    continue
                
                # 获取图片标题
                caption = img.get("caption", f"图{img.get('position', {}).get('image_index', 0)}")
                
                # 调用视觉大模型处理图片
                context = f"章节: {section_name}, 图片标题: {caption}"
                description = await vision_client.describe_image(str(image_path), context)
                
                # 构建图片描述文本
                image_desc = f"\n[图片: {caption}]\n{description}\n"
                image_descriptions.append((img.get("position", {}).get("paragraph_index", 0), image_desc))
            
            # 将图片描述插入到内容中（按段落索引排序）
            if image_descriptions:
                # 按段落索引排序
                image_descriptions.sort(key=lambda x: x[0])
                
                # 将图片描述追加到内容末尾（简化处理）
                # 在实际应用中，可以根据段落索引插入到对应位置
                content_parts = [content]
                for _, desc in image_descriptions:
                    content_parts.append(desc)
                
                content = '\n'.join(content_parts)
            
            return content
        except Exception as e:
            logger.error(f"处理图片失败: {str(e)}", exc_info=True)
            return content






    def _merge_and_validate_metadata(self, filename_metadata: Dict, document_metadata: Dict) -> Dict:
        """
        合并文件名提取的元数据和文档内容提取的元数据，以文档内容为准

        Args:
            filename_metadata: 从文件名提取的元数据
            document_metadata: 从文档内容提取的元数据

        Returns:
            合并后的元数据字典，以文档内容为准
        """
        merged = {}

        # 定义需要检查的字段
        fields = ['course_name', 'student_id', 'student_name', 'assignment_title']

        for field in fields:
            filename_value = filename_metadata.get(field)
            document_value = document_metadata.get(field)

            # 优先使用文档内容中的数据
            if document_value is not None and document_value != "":
                merged[field] = document_value
                logger.info(f"字段 '{field}' 使用文档数据: '{document_value}'")
                # 如果文件名数据存在但与文档数据不匹配，记录警告
                if filename_value and filename_value != document_value:
                    logger.warning(f"字段 '{field}' 文件名数据与文档数据不匹配: 文件名='{filename_value}', 文档='{document_value}'")
            # 如果文档数据不存在，使用文件名数据
            elif filename_value is not None and filename_value != "":
                merged[field] = filename_value
                logger.info(f"字段 '{field}' 使用文件名数据补充: '{filename_value}'")
            else:
                merged[field] = ''

        return merged


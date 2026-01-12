"""
Extract metadata from documents
"""
import re
import json
from typing import Dict, Optional, List
from docx import Document
from app.core.file_processor.processor import FileProcessor
from app.core.document_structure.document_processor import DocumentProcessor
from app.utils.logger import get_logger

logger = get_logger("metadata_extractor")


class MetadataExtractor:
    """Extract metadata from documents"""
    
    def __init__(self):
        self.file_processor = FileProcessor()
    
    async def extract_from_filename(self, filename: str) -> Dict:
        """
        从文件名提取元数据，使用大模型
        
        Args:
            filename: 文件名
        
        Returns:
            包含元数据的字典
        """
        try:
            return await self._extract_with_llm(filename)
        except Exception as e:
            logger.warning(f"使用大模型提取文件名信息失败: {str(e)}")
            return {}
    
    async def _extract_with_llm(self, filename: str) -> Dict:
        """
        使用大模型从文件名提取元数据
        
        Args:
            filename: 文件名
        
        Returns:
            包含元数据的字典，如果提取失败返回空字典
        """
        from app.core.llm_integration.client import LLMClient
        from app.config import settings
        
        try:
            # 使用文件名提取专用配置，如果未配置则使用默认配置
            llm_client = LLMClient(
                api_key=settings.LLM_FILENAME_EXTRACT_API_KEY or settings.LLM_API_KEY,
                api_base=settings.LLM_FILENAME_EXTRACT_API_BASE or settings.LLM_API_BASE,
                model=settings.LLM_FILENAME_EXTRACT_MODEL or settings.LLM_MODEL,
                timeout=settings.LLM_FILENAME_EXTRACT_TIMEOUT or settings.LLM_TIMEOUT,
                max_retries=settings.LLM_FILENAME_EXTRACT_MAX_RETRIES or settings.LLM_MAX_RETRIES
            )
            
            prompt = f"""请从以下文件名中提取信息，并以JSON格式输出。

文件名：{filename}

请提取以下信息：
1. course_name（课程名）
2. student_id（学号，通常是数字）
3. student_name（学生姓名）
4. assignment_title（报告题目名，去除文件扩展名）

要求：
- 如果某个字段无法确定，请设置为null
- 必须输出有效的JSON格式
- 不要添加任何前缀或后缀文字
- 直接输出JSON对象，格式如下：
{{"course_name": "课程名", "student_id": "学号", "student_name": "姓名", "assignment_title": "报告题目"}}

请直接输出JSON："""

            messages = [
                {
                    "role": "system",
                    "content": "你是一个专业的文档处理助手，擅长从文件名中提取结构化信息。请严格按照要求输出JSON格式。"
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ]
            
            response = await llm_client._call_api(messages, temperature=0.1)
            
            if not response:
                return {}
            
            # 尝试解析JSON响应
            import json
            # 移除可能的markdown代码块标记
            response = response.strip()
            if response.startswith("```"):
                # 提取代码块中的内容
                import re
                json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', response, re.DOTALL)
                if json_match:
                    response = json_match.group(1)
                else:
                    # 如果没有代码块标记，尝试直接提取JSON
                    json_match = re.search(r'\{.*\}', response, re.DOTALL)
                    if json_match:
                        response = json_match.group(0)
            
            # 解析JSON
            try:
                metadata = json.loads(response)
                # 验证字段
                result = {}
                if 'course_name' in metadata:
                    result['course_name'] = metadata['course_name']
                if 'student_id' in metadata:
                    result['student_id'] = metadata['student_id']
                if 'student_name' in metadata:
                    result['student_name'] = metadata['student_name']
                if 'assignment_title' in metadata:
                    result['assignment_title'] = metadata['assignment_title']
                
                logger.debug(f"大模型成功提取文件名信息: {result}")
                return result
            except json.JSONDecodeError as e:
                logger.warning(f"大模型返回的JSON格式无效: {response[:200]}")
                return {}
                
        except Exception as e:
            logger.warning(f"使用大模型提取文件名信息时出错: {str(e)}")
            return {}
    
    async def _extract_report_title_from_filename(self, filename: str) -> Optional[str]:
        """
        从文件名中提取报告名称，使用大模型
        
        Args:
            filename: 文件名
            
        Returns:
            报告名称，如果无法提取则返回None
        """
        try:
            metadata = await self._extract_with_llm(filename)
            return metadata.get('assignment_title')
        except Exception as e:
            logger.warning(f"使用大模型提取报告标题失败: {str(e)}")
            return None
    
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
        
        return None
    
    def extract_from_document(self, file_path: str) -> Dict:
        """Extract metadata from document content (supports both .docx and .doc)"""
        import os
        file_path_lower = file_path.lower()
        metadata = {}
        
        if file_path_lower.endswith('.docx'):
            # 处理 .docx 文件
            doc = self.file_processor.read_docx(file_path)
            
            # Extract from first table (usually contains metadata)
            if doc.tables:
                first_table = doc.tables[0]
                for row in first_table.rows:
                    if len(row.cells) >= 2:
                        key = row.cells[0].text.strip()
                        value = row.cells[1].text.strip()

                        # Map common keys
                        if '学号' in key or 'student' in key.lower():
                            metadata['student_id'] = value
                        elif '姓名' in key or 'name' in key.lower():
                            metadata['student_name'] = value
                        elif '课程' in key or 'course' in key.lower():
                            metadata['course_name'] = value
                        elif '标题' in key or 'title' in key.lower():
                            metadata['title'] = value

            # Extract from paragraphs (look for title, author, etc.)
            if doc.paragraphs:
                # First paragraph might be title
                if doc.paragraphs[0].text.strip():
                    metadata['document_title'] = doc.paragraphs[0].text.strip()
        
        elif file_path_lower.endswith('.doc'):
            # 处理 .doc 文件 - 只能从文本中提取基本信息
            try:
                text = self.file_processor.extract_text_from_doc(file_path, start_from_page=1)
                # 提取前几行作为可能的标题
                lines = text.split('\n')[:10]
                for line in lines:
                    line = line.strip()
                    if line and len(line) > 5:
                        # 尝试识别标题
                        if not metadata.get('document_title'):
                            metadata['document_title'] = line
                        break
            except Exception as e:
                logger.warning(f"从 .doc 文件提取元数据失败: {str(e)}")
        
        return metadata
    
    async def extract_sections(self, file_path: str, expected_sections: Optional[List[str]] = None, start_from_page: int = 1, filename: Optional[str] = None, process_images: bool = True) -> Dict[str, str]:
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
        
        Returns:
            Dictionary mapping section names (as found in document) to their content
        """
        # 使用DocumentStructureConverter获取结构化数据
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        structure_converter = DocumentStructureConverter()
        structured_data = await structure_converter.convert_to_structured_data(
            file_path, 
            filename or "", 
            expected_sections=expected_sections
        )
        
        # 从结构化数据中获取章节信息
        sections_data = structured_data.get("sections", {})
        section_headers = structured_data.get("section_headers", [])
        
        # 如果没有章节，返回空字典
        if not sections_data:
            logger.warning("结构化数据中未找到任何章节")
            return {}
        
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
            # 处理不同的数据格式：.doc文件返回字符串，.docx文件返回字典
            if isinstance(section_info, str):
                # .doc文件格式：section_info是字符串内容
                section_info = {
                    "content": section_info,
                    "start_index": 0,
                    "end_index": 0,
                    "paragraph_indices": [],
                    "section_name": section_name
                }
            elif not isinstance(section_info, dict):
                # 如果既不是字符串也不是字典，跳过
                logger.warning(f"章节 '{section_name}' 的数据格式不正确: {type(section_info)}")
                continue
            
            # 如果有期望章节，进行匹配
            matched_section_name = section_name
            if expected_sections:
                matched = match_section_name(section_name)
                if matched:
                    matched_section_name = matched
                else:
                    # 如果不匹配期望章节，可以选择跳过或保留
                    # 这里选择保留，但标记为未匹配
                    pass
            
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
    
    async def extract_all_metadata(self, file_path: str, filename: str, expected_sections: Optional[List[str]] = None, start_from_page: int = 1, process_images: bool = True) -> Dict:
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
        
        Returns:
            Dictionary containing all extracted metadata
        """
        metadata = {
            'filename': filename,
            'sections': {},
            'word_count': 0,
            'page_count': 0,
        }
        
        # Extract from filename (使用大模型)
        filename_metadata = await self.extract_from_filename(filename)
        metadata.update(filename_metadata)
        
        # Extract from document
        doc_metadata = self.extract_from_document(file_path)
        metadata.update(doc_metadata)
        
        # Extract sections (with expected sections for better matching)
        sections = await self.extract_sections(file_path, expected_sections=expected_sections, start_from_page=start_from_page, filename=filename, process_images=process_images)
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
        save_assets: bool = True
    ) -> Dict:
        """
        提取完整的文档结构（使用DocumentStructureConverter）
        
        Args:
            file_path: 文档文件路径
            filename: 文件名
            expected_sections: 期望的章节列表
            start_from_page: 从第几页开始处理
            save_assets: 是否保存资源文件（图片、表格等）
        
        Returns:
            完整的结构化数据字典
        """
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        converter = DocumentStructureConverter()
        # convert_to_structured_data 方法不支持 save_assets 参数，但会在内部处理资源保存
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


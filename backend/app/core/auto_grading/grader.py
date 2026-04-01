"""
Automatic grading service
"""
from typing import Dict, List, Optional
from sqlalchemy.orm import Session
from app.models.grading import GradingRule
from app.models.llm_config import UserLLMConfig
from app.core.llm_integration.client import LLMClient
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.core.document_structure.section_matcher import SectionMatcher
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.logger import get_logger, insufficient_sections_logger

logger = get_logger("auto_grader")


class AutoGrader:
    """Automatic grading service"""
    
    def __init__(self, db: Session, user_id: Optional[int] = None):
        self.db = db
        self.user_id = user_id
        self.metadata_extractor = MetadataExtractor()

        # Initialize LLM client with user-specific config if available
        # Support selecting config by ID, or use active config
        llm_config = None
        if user_id:
            # If config_id is provided, use it; otherwise use active config
            config_id = getattr(self, '_config_id', None)
            if config_id:
                llm_config = db.query(UserLLMConfig).filter(
                    UserLLMConfig.id == config_id,
                    UserLLMConfig.user_id == user_id
                ).first()
            else:
                llm_config = db.query(UserLLMConfig).filter(
                    UserLLMConfig.user_id == user_id,
                    UserLLMConfig.is_active == True
                ).first()

        if llm_config:
            api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
            self.llm_client = LLMClient(
                api_key=api_key,
                api_base=llm_config.api_base,
                model=llm_config.model,
                timeout=llm_config.timeout,
                max_retries=llm_config.max_retries,
                request_interval_seconds=llm_config.request_interval_seconds if getattr(llm_config, 'request_interval_seconds', None) is not None else None
            )
        else:
            # Fall back to default settings
            self.llm_client = LLMClient()

        # Initialize section matcher with the same LLM client
        self.section_matcher = SectionMatcher(self.llm_client)
    
    def set_config_id(self, config_id: Optional[int]):
        """Set the LLM config ID to use (for selecting specific config)"""
        self._config_id = config_id
    
    async def grade_submission(
        self,
        submission_id: int = 0,  # 允许为0，表示不关联submission
        file_path: str = None,
        filename: str = None,
        student_name: str = "学生",
        course_name: str = "课程"
    ) -> Dict:
        """Grade a submission automatically (can be used without submission_id)"""
        
        # Get active grading rules (所有启用的规则，不区分课程)
        rules = self.db.query(GradingRule).filter(
            GradingRule.is_active == True
        ).order_by(GradingRule.priority.desc()).all()
        
        # Check if rules exist
        if not rules:
            raise Exception(
                "没有配置启用的评分规则。\n"
                "请先在规则配置页面创建并启用评分规则后再进行自动批改。"
            )
        
        logger.debug(f"找到 {len(rules)} 条启用的评分规则（不区分课程）")
        
        # Extract expected section names from rules
        expected_sections = [rule.section_type for rule in rules]

        # Extract metadata and sections (with expected sections for better matching)
        metadata = await self.metadata_extractor.extract_all_metadata(
            file_path,
            filename,
            expected_sections=expected_sections,
            process_images=False  # 暂时禁用图片处理，避免429错误
        )
        sections = metadata.get('sections', {})

        # Get document section names for LLM matching
        document_section_names = list(sections.keys())

        # Use LLM for intelligent section matching
        logger.info(f"开始使用大模型匹配章节 - 文档章节: {document_section_names}, 规则章节: {expected_sections}")
        llm_matches = await self.section_matcher.match_sections_with_llm(
            document_section_names,
            expected_sections,
            course_name=course_name,
            student_name=student_name
        )

        # Build prompt templates for each section with LLM matching results
        prompt_templates = {}
        section_scores = {}

        # Process LLM matching results and create templates
        for rule in rules:
            rule_section_type = rule.section_type

            # Check if this rule section was matched by LLM
            matched_doc_sections = [
                doc_section for doc_section, matched_rule in llm_matches.items()
                if matched_rule == rule_section_type
            ]

            if matched_doc_sections:
                # Use the first matched document section (LLM should prioritize the best match)
                best_match = matched_doc_sections[0]

                # Create templates
                prompt_templates[rule_section_type] = rule.prompt_template
                section_scores[rule_section_type] = {
                    'max_score': rule.max_score,
                    'weight': 1.0,
                    'rule_id': rule.id
                }

                logger.info(f"LLM章节匹配: '{best_match}' -> '{rule_section_type}'")
            else:
                # No LLM match found - try fuzzy matching as fallback
                logger.warning(f"规则章节 '{rule_section_type}' 未找到LLM匹配，尝试模糊匹配")
                # For fallback matching, we don't need to track mapping since LLM matches take precedence
                fallback_match = self._find_fallback_match(rule_section_type, sections.keys(), llm_matches)
                if fallback_match:
                    # Add to llm_matches for consistency
                    llm_matches[fallback_match] = rule_section_type
                    prompt_templates[rule_section_type] = rule.prompt_template
                    section_scores[rule_section_type] = {
                        'max_score': rule.max_score,
                        'weight': 1.0,
                        'rule_id': rule.id
                    }
                    logger.info(f"模糊匹配成功: '{fallback_match}' -> '{rule_section_type}'")
                else:
                    logger.warning(f"规则章节 '{rule_section_type}' 无法匹配任何文档章节")

        # Remap sections to use rule section types based on llm_matches
        remapped_sections = {}
        for doc_section_name, content in sections.items():
            if doc_section_name in llm_matches:
                rule_section_type = llm_matches[doc_section_name]
                remapped_sections[rule_section_type] = content
            else:
                # Keep unmatched sections with original name
                remapped_sections[doc_section_name] = content

        sections = remapped_sections
        
        # Check if any sections have matching rules
        if not prompt_templates:
            available_sections = list(sections.keys())
            expected_section_names = [rule.section_type for rule in rules]
            error_msg = (
                f"文档中的章节（{', '.join(available_sections)}）没有匹配的评分规则。\n"
                f"评分规则中期望的章节：{', '.join(expected_section_names)}\n"
                f"请检查章节名称是否匹配，或为课程 '{course_name}' 配置相应的评分规则。"
            )
            raise Exception(error_msg)
        
        # Build matched sections dict: {document_section_name: content}
        # Use the original structured data to get complete section content
        matched_sections = {}
        from app.core.document_structure.structure_converter import DocumentStructureConverter
        structure_converter = DocumentStructureConverter()

        # Re-extract sections to ensure we have complete content
        try:
            structured_data = await structure_converter.convert_to_structured_data(
                file_path, filename, expected_sections=expected_sections
            )
            structured_sections = structured_data.get("sections", {})

            # 获取文档的段落数据、章节标题信息和统一的文档元素序列
            paragraphs_data = structured_data.get("paragraphs", [])
            section_headers = structured_data.get("section_headers", [])
            document_elements = structured_data.get("document_elements", [])  # 统一的文档元素序列

            # 构建章节标题到位置的映射
            section_positions = {}
            for header in section_headers:
                section_name = header.get("section_name", "")
                if section_name:
                    section_positions[section_name] = {
                        "index": header.get("index", 0),
                        "text": header.get("text", ""),
                        "format": header.get("format", {})
                    }
            logger.debug(f"可用的section_positions: {list(section_positions.keys())}")
            logger.debug(f"LLM匹配结果: {llm_matches}")

            # 🚀 优化内容提取逻辑：基于统一的文档元素序列进行精确提取
            logger.info("🎯 开始基于文档元素序列提取章节内容...")

            # 1. 收集所有匹配到的章节及其在文档元素序列中的位置
            matched_chapters = []
            for doc_section, rule_section in llm_matches.items():
                if rule_section in prompt_templates:
                    # 查找章节在文档元素序列中的位置
                    section_element_index = None

                    # 优先从section_positions查找（章节标题位置）
                    if doc_section in section_positions:
                        section_pos = section_positions[doc_section]["index"]
                        # 在document_elements中找到对应的元素索引
                        for i, element in enumerate(document_elements):
                            if element["type"] == "paragraph" and element["data"]["index"] == section_pos:
                                section_element_index = i
                                logger.info(f"📍 章节 '{doc_section}' 找到元素位置: 元素{i} (段落{section_pos})")
                                break
                    else:
                        # 如果找不到，尝试从文档元素中搜索章节标题
                        for i, element in enumerate(document_elements):
                            if element["type"] == "paragraph":
                                para_text = element["data"].get("text", "").strip()
                                if doc_section in para_text or para_text == doc_section:
                                    section_element_index = i
                                    logger.info(f"🔍 章节 '{doc_section}' 通过内容搜索找到元素位置: 元素{i}")
                                    break

                    if section_element_index is not None:
                        matched_chapters.append({
                            'name': doc_section,
                            'rule_section': rule_section,
                            'element_index': section_element_index  # 使用元素索引而不是段落索引
                        })
                    else:
                        logger.warning(f"❌ 无法找到章节 '{doc_section}' 的元素位置")

            # 2. 按照元素位置排序章节
            matched_chapters.sort(key=lambda x: x['element_index'])
            logger.info(f"📋 排序后的章节元素位置: {[(c['name'], c['element_index']) for c in matched_chapters]}")

            # 3. 为每个章节提取内容（基于文档元素序列）
            for i, chapter in enumerate(matched_chapters):
                doc_section = chapter['name']
                start_element_idx = chapter['element_index']

                # 确定结束位置：下一个章节的元素位置，或文档末尾
                if i < len(matched_chapters) - 1:
                    end_element_idx = matched_chapters[i + 1]['element_index']
                else:
                    end_element_idx = len(document_elements)  # 文档末尾

                logger.info(f"📖 章节 '{doc_section}' 内容范围: 元素{start_element_idx + 1} 到 元素{end_element_idx - 1}")

                # 提取内容：从章节标题后的元素到下一个章节前
                content_parts = []
                for j in range(start_element_idx + 1, end_element_idx):  # +1 跳过章节标题
                    if j < len(document_elements):
                        element = document_elements[j]
                        if element["type"] == "paragraph":
                            # 处理段落元素
                            para_text = element["data"].get("text", "").strip()
                            if para_text:  # 只添加非空段落
                                content_parts.append(para_text)
                        elif element["type"] == "table":
                            # 处理表格元素：转换为markdown格式
                            table_data = element["data"]
                            table_markdown = self._convert_table_to_markdown(table_data)
                            if table_markdown:
                                content_parts.append(f"\n{table_markdown}\n")

                content = "\n".join(content_parts).strip()
                matched_sections[doc_section] = content

                logger.info(f"✅ 章节 '{doc_section}' 提取内容: {len(content)}字")
                if len(content) == 0:
                    logger.warning(f"⚠️  章节 '{doc_section}' 内容为空！范围: 元素{start_element_idx + 1}-{end_element_idx - 1}")
        except Exception as e:
            logger.warning(f"重新提取章节内容失败，使用原始sections: {str(e)}")
            for doc_section, rule_section in llm_matches.items():
                if rule_section in prompt_templates:
                    matched_sections[doc_section] = sections.get(rule_section, "")

        # 将 matched_sections 按规则章节名重映射，供 batch_grade_sections 使用（使用完整提取的内容）
        sections_for_grading = {}
        for doc_section, content in matched_sections.items():
            if doc_section in llm_matches and llm_matches[doc_section] in prompt_templates:
                sections_for_grading[llm_matches[doc_section]] = content
        # 对未从文档元素提取到的规则章节，使用 metadata 的 sections 作为兜底
        for rule_section in prompt_templates:
            if rule_section not in sections_for_grading and rule_section in sections:
                sections_for_grading[rule_section] = sections[rule_section]

        logger.debug(f"成功匹配的章节: {list(matched_sections.keys())}")
        if len(sections_for_grading) < len(expected_sections):
            unmatched_rules = [r.section_type for r in rules if r.section_type not in sections_for_grading]
            logger.warning(f"以下评分规则未找到匹配的章节: {unmatched_rules}")

        # 检查是否匹配到足够的规则章节（不少于8个）
        MIN_REQUIRED_SECTIONS = 8
        if len(sections_for_grading) < MIN_REQUIRED_SECTIONS:
            insufficient_sections_logger.warning(
                f"文档章节不足 - 文件名: {filename}, "
                f"匹配到的章节数量: {len(sections_for_grading)}, "
                f"要求的章节数量: {MIN_REQUIRED_SECTIONS}, "
                f"匹配到的章节: {', '.join(sections_for_grading.keys())}, "
                f"未匹配的规则: {', '.join([r.section_type for r in rules if r.section_type not in sections_for_grading])}"
            )
            logger.warning(f"文档 '{filename}' 匹配到的章节数量 ({len(sections_for_grading)}) 不足 {MIN_REQUIRED_SECTIONS} 个，已记录到不足章节日志")

        # Grade sections using LLM（使用完整提取的章节内容）
        sections_to_grade = sections_for_grading if sections_for_grading else sections
        logger.info(f"开始使用LLM进行章节批改 - 待批改章节数量: {len(prompt_templates)}")
        grading_results = await self.llm_client.batch_grade_sections(
            sections_to_grade,
            prompt_templates,
            section_max_scores={k: v.get("max_score", 10.0) for k, v in section_scores.items()},
            student_name=student_name,
            course_name=course_name
        )

        # 记录批改结果统计信息
        successful_grades = sum(1 for result in grading_results.values()
                              if result.get('confidence', 0) > 0)
        failed_grades = len(grading_results) - successful_grades

        logger.info(f"批改完成 - 成功: {successful_grades}, 失败: {failed_grades}")

        # 记录每个章节的批改详情
        for section_name, result in grading_results.items():
            confidence = result.get('confidence', 0)
            deduction = result.get('score_deduction', 0)
            logger.debug(f"章节批改详情 - {section_name}: 扣分={deduction}, 置信度={confidence:.2f}")

        # Calculate scores
        total_score = 0.0
        detailed_scores = {}
        confidence_scores = []

        for section_type, result in grading_results.items():
            if section_type in section_scores:
                max_score = section_scores[section_type]['max_score']
                if result.get('grading_failed'):
                    score = 0.0
                    deduction = max_score
                else:
                    deduction = result.get('score_deduction', 0)
                    score = max(0, max_score - deduction)

                detailed_scores[section_type] = {
                    'score': score,
                    'max_score': max_score,
                    'weight': 1.0,
                    'deduction': deduction if not result.get('grading_failed') else max_score,
                    'reason': result.get('reason', ''),
                    'suggestion': result.get('suggestion', ''),
                    'examples': result.get('examples', []),
                    'details': result.get('details', []),
                    'confidence': result.get('confidence', 0.5)
                }

                total_score += score
                confidence_scores.append(result.get('confidence', 0.5))

        # Calculate average confidence
        avg_confidence = sum(confidence_scores) / len(confidence_scores) if confidence_scores else 0.5

        # Generate improvement suggestions
        improvement_suggestions = self._generate_improvement_suggestions(detailed_scores)

        return {
            'total_score': round(total_score, 2),
            'detailed_scores': detailed_scores,
            'ai_analysis': {
                'sections': grading_results,
                'matched_sections': matched_sections,  # LLM匹配的章节内容 {文档章节: 内容}
                'section_mapping': llm_matches,  # 章节映射关系 {文档章节: 规则章节}
                'metadata': metadata,
                'confidence': avg_confidence
            },
            'improvement_suggestions': improvement_suggestions,
            'confidence_score': avg_confidence
        }

    def _detect_section_level(self, text: str) -> Optional[int]:
        """
        检测章节层级（简化版本）
        """
        import re
        text = text.strip()
        if not text or len(text) > 150:
            return None

        # 检查数字编号层级
        if re.match(r'^\d+[\.、]', text):  # 1. 2. 等
            return 1
        elif re.match(r'^\d+\.\d+[\.、]', text):  # 1.1. 1.2. 等
            return 2
        elif re.match(r'^\d+\.\d+\.\d+[\.、]', text):  # 1.1.1 等
            return 3

        # 检查中文编号
        if re.match(r'^[一二三四五六七八九十]+[、．]', text):
            return 1

        # 默认认为是章节标题
        return 1

    def _generate_improvement_suggestions(self, detailed_scores: Dict) -> str:
        """Generate improvement suggestions from detailed scores"""
        suggestions = []
        
        for section_type, score_info in detailed_scores.items():
            if score_info['deduction'] > 0:
                suggestions.append(
                    f"{section_type}: {score_info['suggestion']}"
                )
        
        return "\n\n".join(suggestions) if suggestions else "整体表现良好，继续保持。"

    def _find_fallback_match(self, rule_section: str, available_sections: List[str], existing_mappings: Dict[str, str]) -> Optional[str]:
        """
        使用模糊匹配作为LLM匹配的备用方案

        Args:
            rule_section: 规则章节名称
            available_sections: 可用的文档章节列表
            existing_mappings: 已存在的映射关系

        Returns:
            最佳匹配的文档章节名称，如果没有找到则返回None
        """
        def normalize_text(text: str) -> str:
            """标准化文本用于比较"""
            import re
            text = re.sub(r'\s+', '', text)
            text = text.replace('：', '').replace(':', '').replace('、', '').replace(',', '').replace('，', '')
            text = text.replace('。', '').replace('.', '').replace('（', '').replace('(', '').replace('）', '').replace(')', '')
            return text.lower().strip()

        def calculate_similarity(text1: str, text2: str) -> float:
            """计算两个文本的相似度"""
            set1 = set(normalize_text(text1))
            set2 = set(normalize_text(text2))

            if not set1 or not set2:
                return 0.0

            intersection = len(set1 & set2)
            union = len(set1 | set2)

            return intersection / union if union > 0 else 0.0

        # 过滤已使用的章节
        used_sections = set(existing_mappings.keys())
        available_sections = [s for s in available_sections if s not in used_sections]

        if not available_sections:
            return None

        best_match = None
        best_score = 0.0

        for doc_section in available_sections:
            # 精确匹配
            if normalize_text(doc_section) == normalize_text(rule_section):
                return doc_section

            # 包含匹配
            if (normalize_text(rule_section) in normalize_text(doc_section) or
                normalize_text(doc_section) in normalize_text(rule_section)):
                return doc_section

            # 相似度匹配
            similarity = calculate_similarity(doc_section, rule_section)
            if similarity > best_score and similarity >= 0.4:  # 降低阈值作为备用匹配
                best_score = similarity
                best_match = doc_section

        return best_match if best_score >= 0.4 else None

    def _convert_table_to_markdown(self, table_data: Dict) -> str:
        """
        将表格数据转换为Markdown格式

        Args:
            table_data: 表格数据字典

        Returns:
            Markdown格式的表格字符串
        """
        try:
            data = table_data.get("data", [])
            if not data:
                return ""

            # 构建Markdown表格
            markdown_lines = []

            for i, row in enumerate(data):
                # 将行数据转换为Markdown表格行
                row_text = " | ".join(str(cell).strip() for cell in row)
                markdown_lines.append(f"| {row_text} |")

                # 在第一行后添加分隔符行
                if i == 0:
                    separator = " | ".join("---" for _ in row)
                    markdown_lines.append(f"| {separator} |")

            return "\n".join(markdown_lines)

        except Exception as e:
            logger.warning(f"表格转换为Markdown失败: {str(e)}")
            return "[表格内容解析失败]"


"""
Automatic grading service
"""
from typing import Dict, List, Optional
from sqlalchemy.orm import Session
from app.models.grading import GradingRule
from app.models.llm_config import UserLLMConfig
from app.core.llm_integration.client import LLMClient
from app.core.metadata_extractor.extractor import MetadataExtractor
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
            self.llm_client = LLMClient(
                api_key=llm_config.api_key,
                api_base=llm_config.api_base,
                model=llm_config.model,
                timeout=llm_config.timeout,
                max_retries=llm_config.max_retries
            )
        else:
            # Fall back to default settings
            self.llm_client = LLMClient()
    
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
        
        # Build prompt templates for each section with fuzzy matching
        prompt_templates = {}
        section_scores = {}
        section_mapping = {}  # Maps document section names to rule section types
        
        def normalize_text(text: str) -> str:
            """Normalize text for comparison (remove spaces, punctuation)"""
            import re
            # 去除所有空白字符
            text = re.sub(r'\s+', '', text)
            # 去除常见标点
            text = text.replace('：', '').replace(':', '').replace('、', '').replace(',', '').replace('，', '')
            text = text.replace('。', '').replace('.', '').replace('（', '').replace('(', '').replace('）', '').replace(')', '')
            return text.lower().strip()
        
        def calculate_similarity(text1: str, text2: str) -> float:
            """Calculate similarity between two texts (0.0 to 1.0)"""
            # 使用简单的字符重叠度计算相似度
            set1 = set(normalize_text(text1))
            set2 = set(normalize_text(text2))
            
            if not set1 or not set2:
                return 0.0
            
            intersection = len(set1 & set2)
            union = len(set1 | set2)
            
            if union == 0:
                return 0.0
            
            return intersection / union
        
        def fuzzy_match(doc_section: str, rule_section: str, threshold: float = 0.6) -> bool:
            """
            Fuzzy match between document section and rule section.
            Uses multiple matching strategies for better accuracy.
            
            Args:
                doc_section: Section name found in document
                rule_section: Section name from grading rule
                threshold: Similarity threshold (0.0 to 1.0)
            
            Returns:
                True if sections match, False otherwise
            """
            # Strategy 1: Exact match (after normalization)
            doc_normalized = normalize_text(doc_section)
            rule_normalized = normalize_text(rule_section)
            
            if doc_normalized == rule_normalized:
                return True
            
            # Strategy 2: Contains match (one contains the other)
            if rule_normalized in doc_normalized or doc_normalized in rule_normalized:
                return True
            
            # Strategy 3: Similarity-based match
            similarity = calculate_similarity(doc_section, rule_section)
            if similarity >= threshold:
                return True
            
            # Strategy 4: Word-level match (for multi-word sections)
            # Split by common delimiters and check if significant words overlap
            import re
            doc_words = set(re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z]+', doc_section.lower()))
            rule_words = set(re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z]+', rule_section.lower()))
            
            if doc_words and rule_words:
                # Remove very short words (likely not meaningful)
                doc_words = {w for w in doc_words if len(w) > 1}
                rule_words = {w for w in rule_words if len(w) > 1}
                
                if doc_words and rule_words:
                    # Check if there's significant word overlap
                    overlap = len(doc_words & rule_words)
                    total_unique = len(doc_words | rule_words)
                    if total_unique > 0:
                        word_similarity = overlap / total_unique
                        if word_similarity >= threshold:
                            return True
            
            return False
        
        # Match document sections to rules
        # Use a matching score system to find the best match for each rule
        for rule in rules:
            rule_section_type = rule.section_type
            best_match = None
            best_score = 0.0
            
            # Try exact match first (highest priority)
            if rule_section_type in sections:
                best_match = rule_section_type
                best_score = 1.0
            else:
                # Try fuzzy match and find the best match
                for doc_section_name in sections.keys():
                    # Check if this section is already matched to another rule
                    if doc_section_name in section_mapping.values():
                        continue
                    
                    # Calculate match score
                    if fuzzy_match(doc_section_name, rule_section_type, threshold=0.5):
                        # Calculate similarity score for ranking
                        similarity = calculate_similarity(doc_section_name, rule_section_type)
                        if similarity > best_score:
                            best_match = doc_section_name
                            best_score = similarity
            
            # Only use match if score is above threshold
            if best_match and best_score >= 0.5:
                if best_match == rule_section_type:
                    # Exact match
                    section_mapping[rule_section_type] = rule_section_type
                else:
                    # Fuzzy match - map document section to rule section
                    section_mapping[best_match] = rule_section_type
                
                prompt_templates[rule_section_type] = rule.prompt_template
                section_scores[rule_section_type] = {
                    'max_score': rule.max_score,
                    'weight': rule.weight,
                    'rule_id': rule.id
                }
                
                # Log match for debugging
                if best_match != rule_section_type:
                    logger.debug(f"章节匹配: '{best_match}' -> '{rule_section_type}' (相似度: {best_score:.2f})")
        
        # Remap sections to use rule section types
        remapped_sections = {}
        for doc_section_name, content in sections.items():
            if doc_section_name in section_mapping:
                rule_section_type = section_mapping[doc_section_name]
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
        
        # Log matched sections for debugging
        matched_sections = list(prompt_templates.keys())
        logger.debug(f"成功匹配的章节: {matched_sections}")
        if len(matched_sections) < len(expected_sections):
            unmatched_rules = [r.section_type for r in rules if r.section_type not in matched_sections]
            logger.warning(f"以下评分规则未找到匹配的章节: {unmatched_rules}")

        # 检查是否匹配到足够的规则章节（不少于8个）
        MIN_REQUIRED_SECTIONS = 8
        if len(matched_sections) < MIN_REQUIRED_SECTIONS:
            insufficient_sections_logger.warning(
                f"文档章节不足 - 文件名: {filename}, "
                f"匹配到的章节数量: {len(matched_sections)}, "
                f"要求的章节数量: {MIN_REQUIRED_SECTIONS}, "
                f"匹配到的章节: {', '.join(matched_sections)}, "
                f"未匹配的规则: {', '.join([r.section_type for r in rules if r.section_type not in matched_sections])}"
            )
            logger.warning(f"文档 '{filename}' 匹配到的章节数量 ({len(matched_sections)}) 不足 {MIN_REQUIRED_SECTIONS} 个，已记录到不足章节日志")
        
        # Grade sections using LLM
        grading_results = await self.llm_client.batch_grade_sections(
            sections,
            prompt_templates,
            student_name=student_name,
            course_name=course_name
        )
        
        # Calculate scores
        total_score = 0.0
        detailed_scores = {}
        confidence_scores = []
        
        for section_type, result in grading_results.items():
            if section_type in section_scores:
                max_score = section_scores[section_type]['max_score']
                deduction = result.get('score_deduction', 0)
                score = max(0, max_score - deduction)
                weight = section_scores[section_type]['weight']
                
                detailed_scores[section_type] = {
                    'score': score,
                    'max_score': max_score,
                    'deduction': deduction,
                    'reason': result.get('reason', ''),
                    'suggestion': result.get('suggestion', ''),
                    'examples': result.get('examples', []),
                    'confidence': result.get('confidence', 0.5)
                }
                
                total_score += score * weight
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
                'metadata': metadata,
                'confidence': avg_confidence
            },
            'improvement_suggestions': improvement_suggestions,
            'confidence_score': avg_confidence
        }
    
    def _generate_improvement_suggestions(self, detailed_scores: Dict) -> str:
        """Generate improvement suggestions from detailed scores"""
        suggestions = []
        
        for section_type, score_info in detailed_scores.items():
            if score_info['deduction'] > 0:
                suggestions.append(
                    f"{section_type}: {score_info['suggestion']}"
                )
        
        return "\n\n".join(suggestions) if suggestions else "整体表现良好，继续保持。"


"""
Automatic grading service
"""
import time
from typing import Dict, List, Optional, Set
from sqlalchemy.orm import Session
from app.models.grading import GradingRule
from app.models.llm_config import UserLLMConfig
from app.core.llm_integration.client import LLMClient
from app.core.metadata_extractor.extractor import MetadataExtractor
from app.core.document_structure.section_matcher import SectionMatcher
from app.config import settings
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.grading_merge import clamp_ai_deduction
from app.utils.logger import get_logger, insufficient_sections_logger

logger = get_logger("auto_grader")


def _apply_score_calibration(score: float, max_score: float) -> float:
    """应用评分校准：缩放因子 + 最小扣分率
    
    Args:
        score: 原始得分
        max_score: 满分
    
    Returns:
        校准后的得分
    """
    if not settings.GRADING_CALIBRATION_ENABLED:
        return score
    
    # 1. 应用缩放因子
    scaled_score = score * settings.GRADING_SCORE_SCALING_FACTOR
    
    # 2. 应用最小扣分率
    if settings.GRADING_MIN_DEDUCTION_RATE > 0:
        min_deduction = max_score * settings.GRADING_MIN_DEDUCTION_RATE
        max_allowed_score = max_score - min_deduction
        scaled_score = min(scaled_score, max_allowed_score)
    
    # 3. 应用最高分上限
    if scaled_score > settings.GRADING_MAX_SCORE_CAP:
        scaled_score = settings.GRADING_MAX_SCORE_CAP
    
    return max(0.0, round(scaled_score, 2))


def _is_template_or_instruction_heading(doc_section: str) -> bool:
    """
    课程模板、写作说明里的「伪章节标题」，不作为 document_elements 合并边界，
    避免把学生正文与文末模板糊在同一规则下或切错区间。
    """
    name = (doc_section or "").strip()
    if not name:
        return False
    needles = (
        "XXXX",
        "……",
        "基本内容要求",
        "写作格式要求",
        "成绩评定指标",
        "论文必须严格按照",
        "章节内容及顺序撰写",
        "邮件标题：",
        "文件名：",
        "阅卷记录",
        "本文件装订",
        "电子版发到",
        "结合研究生自己的培养方案",
        "要有自己的观点和见解",
        "能介绍清楚相关理论",
        "必须有丰富的表格",
        "参考文献格式",
        "成绩评定区",
        "(三) 成绩评定指标和评分",
        "（邮件标题：学科前沿-学号-姓名）",
        "（文件名：学科前沿-学号-姓名-论文题目）",
        "阅卷记录表",
    )
    return any(n in name for n in needles)


def _pick_preferred_doc_for_rule(
    matched_doc_sections: List[str], rule_section_type: str
) -> str:
    """多文档标题映射同一规则时：优先非模板说明，其次更长标题（避免文末短标题覆盖带括注的作业章节名）。"""
    if len(matched_doc_sections) == 1:
        return matched_doc_sections[0]

    def sort_key(d: str) -> tuple:
        ds = (d or "").strip()
        bad_tpl = 1 if _is_template_or_instruction_heading(d) else 0
        return (bad_tpl, -len(ds), ds)

    return sorted(matched_doc_sections, key=sort_key)[0]


# 短标题在正文中作子串匹配易误命中；长标题仅在「像标题行」或短段中允许 in 匹配
_MIN_SECTION_HEADING_LEN_FOR_SUBSTRING = 5


def _paragraph_matches_section_heading(para_text: str, doc_section: str) -> bool:
    ds = (doc_section or "").strip()
    pt = (para_text or "").strip()
    if not ds or not pt:
        return False
    if pt == ds:
        return True
    if pt.startswith(ds):
        tail = pt[len(ds) :].strip()
        if not tail:
            return True
        if tail[0] in "：:（(【[":
            return True
        if len(tail) <= 16:
            return True
    if ds not in pt:
        return False
    if len(ds) < _MIN_SECTION_HEADING_LEN_FOR_SUBSTRING:
        return False
    first_line = pt.split("\n", 1)[0].strip()
    if first_line == ds:
        return True
    if first_line.startswith(ds):
        after = first_line[len(ds) :]
        if not after.strip():
            return True
        if after.lstrip()[:1] in "：:（(【[":
            return True
    return len(pt) <= len(ds) + 24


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

        # 投票批改配置（默认关闭）
        self._vote_enabled = False
        self._vote_count = 1
        self._model_weights: dict = {}
        self._extra_llm_clients: List = []
    
    def set_config_id(self, config_id: Optional[int]):
        """Set the LLM config ID to use (for selecting specific config)"""
        self._config_id = config_id

    def set_vote_config(
        self,
        enabled: bool = False,
        count: int = 3,
        weights: Optional[dict] = None,
    ):
        """配置多轮投票批改参数。

        enabled: 是否开启投票
        count: 同一模型模式下每个模型重复调用次数（1~5）
        weights: 不同模型模式下各模型的权重，如 {"1": 1.0, "2": 1.2}
        """
        self._vote_enabled = bool(enabled)
        try:
            self._vote_count = max(1, min(5, int(count)))
        except (TypeError, ValueError):
            self._vote_count = 1
        self._model_weights = weights or {}
        self._extra_llm_clients = []

        if not enabled:
            return

        # 不同模型模式：加载所有已配置的 LLM，创建额外客户端（降级到同模型模式时无需）
        if not self.user_id:
            return
        all_configs = (
            self.db.query(UserLLMConfig)
            .filter(UserLLMConfig.user_id == self.user_id)
            .all()
        )
        if len(all_configs) < 2:
            # 只配置了一个模型：自动降级为同模型模式
            return
        active_id = getattr(self, "_config_id", None)
        if active_id is None:
            active = (
                self.db.query(UserLLMConfig)
                .filter(UserLLMConfig.user_id == self.user_id, UserLLMConfig.is_active == True)
                .first()
            )
            active_id = active.id if active else None
        for cfg in all_configs:
            if cfg.id == active_id:
                continue
            try:
                api_key = decrypt_api_key(cfg.api_key, settings.SECRET_KEY) or cfg.api_key
                client = LLMClient(
                    api_key=api_key,
                    api_base=cfg.api_base,
                    model=cfg.model,
                    timeout=cfg.timeout,
                    max_retries=cfg.max_retries,
                    request_interval_seconds=cfg.request_interval_seconds,
                )
                self._extra_llm_clients.append((cfg.id, client))
            except Exception as e:
                logger.warning("加载额外 LLM 配置失败 config_id=%s error=%s", cfg.id, str(e))
    
    async def grade_submission(
        self,
        submission_id: int = 0,  # 允许为0，表示不关联submission
        file_path: str = None,
        filename: str = None,
        student_name: str = "学生",
        course_name: str = "课程"
    ) -> Dict:
        """Grade a submission automatically (can be used without submission_id)"""
        wall_t0 = time.perf_counter()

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

        # 先只做章节标题轮廓（不拼接各节正文），章节匹配后再用文档元素序列截取合并正文
        metadata = await self.metadata_extractor.extract_all_metadata(
            file_path,
            filename,
            expected_sections=expected_sections,
            process_images=False,
            section_outline_only=True,
        )
        sections = metadata.get('sections', {})
        report_title = metadata.get("assignment_title") or ""
        if not isinstance(report_title, str):
            report_title = ""
        report_title = report_title.strip()
        if not report_title:
            # 兜底：用文件名（不含路径）作为题目线索
            try:
                import os
                report_title = os.path.basename(filename or "").strip()
            except Exception:
                report_title = ""

        # Get document section names for LLM matching
        document_section_names = list(sections.keys())

        # 以规则标准章节名为准；大模型匹配，失败时用标题精确/规范化回退（见 SectionMatcher）
        std_names = SectionMatcher.unique_standard_sections(expected_sections)
        logger.info(
            f"章节匹配 - 标准章节(去重){len(std_names)}个: {std_names}; "
            f"文档标题{len(document_section_names)}个: {document_section_names}"
        )
        llm_matches = await self.section_matcher.match_sections(
            document_section_names,
            expected_sections,
            course_name=course_name,
            student_name=student_name,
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
                best_match = _pick_preferred_doc_for_rule(
                    matched_doc_sections, rule_section_type
                )

                # Create templates
                prompt_templates[rule_section_type] = rule.prompt_template
                section_scores[rule_section_type] = {
                    'max_score': rule.max_score,
                    'weight': 1.0,
                    'rule_id': rule.id
                }

                logger.info(f"章节匹配: '{best_match}' -> '{rule_section_type}'")
            else:
                logger.warning(
                    f"标准章节 '{rule_section_type}' 仍未匹配到文档标题"
                )

        # 每条启用规则均参与计分与前端展示：未匹配到文档章节的规则也要有 section_scores（不进入 prompt_templates，不调用 LLM）
        for rule in rules:
            st = rule.section_type
            if st not in section_scores:
                section_scores[st] = {
                    "max_score": rule.max_score,
                    "weight": 1.0,
                    "rule_id": rule.id,
                }

        # 注意：章节正文的“精准切段”主路在后面基于 document_elements 做。
        # 这里保留原始 sections（metadata/extractor 提取结果）用于：
        # - 结构化切段失败时的兜底
        # - 未被 document_elements 覆盖到的规则章节补齐
        sections_raw = dict(sections or {})
        _section_merge_sep = "\n\n---\n\n"
        
        # Check if any sections have matching rules
        if not prompt_templates:
            available_sections = list(sections.keys())
            expected_section_names = [rule.section_type for rule in rules]
            
            if not available_sections:
                # 文档中没有找到任何章节内容，可能是只包含评分标准的模板文档
                error_msg = (
                    f"文档不符合批改要求：未找到任何论文章节内容。\n"
                    f"文档中只包含评分标准表格，没有实际的论文正文内容。\n"
                    f"请提交包含以下章节的完整论文：{', '.join(expected_section_names)}\n"
                    f"如果这是模板文档，请提交实际的学生论文。"
                )
            else:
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
        section_document_order: Optional[List[str]] = None
        extracted_by_rule: Optional[Dict[str, str]] = None
        notes_text: str = ""
        try:
            structured_data = await structure_converter.convert_to_structured_data(
                file_path,
                filename,
                expected_sections=expected_sections,
                fill_section_text=False,
            )

            # 获取章节标题与文档元素序列（正文仅由下方按匹配区间从元素序列截取）
            section_headers = structured_data.get("section_headers", [])
            document_elements = structured_data.get("document_elements", [])  # 统一的文档元素序列

            # 关键补齐：很多文档把“参考文献”放在尾注/脚注里，document_elements 抽不到。
            # 这里提前提取 notes，后续对“参考文献”规则兜底拼接，避免批改缺章缺内容。
            try:
                notes_text = structure_converter._extract_notes_from_docx_path(file_path)  # noqa: SLF001
            except Exception:
                notes_text = ""

            # 构建章节标题到位置的映射
            section_positions = {}
            for header in section_headers:
                section_name = header.get("section_name", "")
                if not section_name:
                    continue
                idx = header.get("index", 0)
                prev = section_positions.get(section_name)
                if prev is None or idx < prev["index"]:
                    section_positions[section_name] = {
                        "index": idx,
                        "text": header.get("text", ""),
                        "format": header.get("format", {}),
                    }
            logger.debug(f"可用的section_positions: {list(section_positions.keys())}")
            logger.debug(f"LLM匹配结果: {llm_matches}")

            # 🚀 优化内容提取逻辑：基于统一的文档元素序列进行精确提取
            logger.info("🎯 开始基于文档元素序列提取章节内容...")

            # 1. 收集所有匹配到的章节及其在文档元素序列中的位置
            matched_chapters = []
            for doc_section, rule_section in llm_matches.items():
                if rule_section in prompt_templates:
                    if _is_template_or_instruction_heading(doc_section):
                        logger.info(
                            "跳过模板/说明性文档标题（不参与章节边界）: %s",
                            doc_section[:80],
                        )
                        continue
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
                                if _paragraph_matches_section_heading(para_text, doc_section):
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

            # 正文先后对应的规则章节名（section_type），供合并/PDF 等稳定排序；去重保留首次出现
            section_document_order = []
            _seen_rule = set()
            for ch in matched_chapters:
                rs = ch.get("rule_section")
                if rs in prompt_templates and rs not in _seen_rule:
                    _seen_rule.add(rs)
                    section_document_order.append(rs)

            # 3. 提取内容：排序后**相邻且同一 rule_section** 的文档标题合并为一段（从首标题后到下一规则首标题前）
            #    避免多小节共属「理论/算法」或「趋势+评价」时被切成仅标题间空隙，导致送 LLM 正文过短或空段。
            if matched_chapters:
                extracted_by_rule = {}
            idx = 0
            n_ch = len(matched_chapters)
            while idx < n_ch:
                rule_section = matched_chapters[idx]["rule_section"]
                nxt = idx + 1
                while nxt < n_ch and matched_chapters[nxt]["rule_section"] == rule_section:
                    nxt += 1
                start_element_idx = matched_chapters[idx]["element_index"]
                if nxt < n_ch:
                    end_element_idx = matched_chapters[nxt]["element_index"]
                else:
                    end_element_idx = len(document_elements)

                logger.info(
                    f"📖 规则 '{rule_section}' 合并提取（含文档标题 {nxt - idx} 个）: "
                    f"元素{start_element_idx + 1} 到 元素{end_element_idx - 1}"
                )

                content_parts: List[str] = []
                for j in range(start_element_idx + 1, end_element_idx):
                    if j < len(document_elements):
                        element = document_elements[j]
                        if element["type"] == "paragraph":
                            para_text = element["data"].get("text", "").strip()
                            if para_text:
                                content_parts.append(para_text)
                        elif element["type"] == "table":
                            table_markdown = self._convert_table_to_markdown(element["data"])
                            if table_markdown:
                                content_parts.append(f"\n{table_markdown}\n")

                merged_content = "\n".join(content_parts).strip()
                prev_rule = (extracted_by_rule.get(rule_section) or "").strip()
                if prev_rule and merged_content:
                    combined = prev_rule + _section_merge_sep + merged_content
                elif merged_content:
                    combined = merged_content
                else:
                    combined = prev_rule

                # 对“参考文献”规则做兜底：如果正文截取不到条目，则把尾注/脚注内容并入
                if notes_text and isinstance(rule_section, str) and "参考文献" in rule_section:
                    if notes_text not in combined:
                        combined = (combined + "\n" + notes_text).strip()
                extracted_by_rule[rule_section] = combined

                for k in range(idx, nxt):
                    doc_section = matched_chapters[k]["name"]
                    matched_sections[doc_section] = combined
                    logger.info(
                        f"✅ 章节 '{doc_section}'（合并至规则 '{rule_section}'）: {len(combined)}字"
                    )

                if len(combined) == 0:
                    logger.warning(
                        f"⚠️  规则 '{rule_section}' 合并段内容为空，范围: 元素{start_element_idx + 1}-{end_element_idx - 1}"
                    )

                idx = nxt
        except Exception as e:
            section_document_order = None
            logger.warning(f"重新提取章节内容失败，使用原始sections: {str(e)}")
            for doc_section, rule_section in llm_matches.items():
                if rule_section in prompt_templates:
                    matched_sections[doc_section] = sections_raw.get(doc_section, "")

        # 供 batch_grade_sections：成功走元素序列合并时直接用 extracted_by_rule，避免同一规则下多 doc 标题重复拼接
        sections_for_grading = {}
        if extracted_by_rule is not None:
            sections_for_grading.update(extracted_by_rule)
        else:
            for doc_section, content in matched_sections.items():
                if doc_section in llm_matches and llm_matches[doc_section] in prompt_templates:
                    rs = llm_matches[doc_section]
                    if rs in sections_for_grading:
                        sections_for_grading[rs] = (
                            sections_for_grading[rs] + _section_merge_sep + content
                        )
                    else:
                        sections_for_grading[rs] = content
        # 对未从文档元素提取到的规则章节，使用 metadata 的 sections 作为兜底
        for rule_section in prompt_templates:
            if rule_section in sections_for_grading:
                continue
            # 优先按 llm_matches 找到映射到该规则的文档标题，再从 sections_raw 取正文（可合并多标题）
            doc_titles = [d for d, rs in llm_matches.items() if rs == rule_section]
            merged = ""
            for dt in doc_titles:
                c = (sections_raw.get(dt) or "").strip()
                if not c:
                    continue
                merged = c if not merged else (merged + _section_merge_sep + c)
            if merged:
                sections_for_grading[rule_section] = merged

        logger.debug(f"成功匹配的章节: {list(matched_sections.keys())}")
        if len(sections_for_grading) < len(expected_sections):
            unmatched_rules = [r.section_type for r in rules if r.section_type not in sections_for_grading]
            logger.warning(f"以下评分规则未找到匹配的章节: {unmatched_rules}")

        min_req = int(getattr(settings, "GRADER_MIN_REQUIRED_MATCHED_SECTIONS", 8) or 8)
        # 文档侧能配上的规则数可能少于规则总数（如必读经典无对应标题），不应再按 8 硬套
        effective_min = max(1, min(min_req, len(prompt_templates)))
        if len(sections_for_grading) < effective_min:
            insufficient_sections_logger.warning(
                f"文档章节不足 - 文件名: {filename}, "
                f"匹配到的章节数量: {len(sections_for_grading)}, "
                f"有效要求数量: {effective_min}（配置上限 {min_req}，当前已匹配规则数 {len(prompt_templates)}）, "
                f"匹配到的章节: {', '.join(sections_for_grading.keys())}, "
                f"未匹配的规则: {', '.join([r.section_type for r in rules if r.section_type not in sections_for_grading])}"
            )
            logger.warning(
                f"文档 '{filename}' 匹配到的章节数量 ({len(sections_for_grading)}) 不足 {effective_min} 个，已记录到不足章节日志"
            )

        # Grade sections using LLM（使用完整提取的章节内容）
        sections_to_grade = sections_for_grading if sections_for_grading else sections_raw
        logger.info(f"开始使用LLM进行章节批改 - 待批改章节数量: {len(prompt_templates)}")
        grading_results = await self.llm_client.batch_grade_sections(
            sections_to_grade,
            prompt_templates,
            section_max_scores={k: v.get("max_score", 10.0) for k, v in section_scores.items()},
            student_name=student_name,
            course_name=course_name,
            report_title=report_title,
            vote_enabled=self._vote_enabled,
            vote_count=self._vote_count if self._vote_enabled else 1,
            extra_clients=self._extra_llm_clients if self._vote_enabled else None,
            model_weights=self._model_weights if self._vote_enabled else {},
        )

        # 未匹配到文档章节的规则：不调用大模型，按「该节未匹配」记满分扣减（得分为 0）
        for st, meta in section_scores.items():
            if st not in grading_results:
                try:
                    mx = float(meta.get("max_score", 10.0) or 10.0)
                except (TypeError, ValueError):
                    mx = 10.0
                grading_results[st] = {
                    "score_deduction": mx,
                    "reason": "文档中未匹配到该评分规则对应的章节，未对正文进行 AI 批改。",
                    "suggestion": "请检查章节标题是否与规则中的章节类型一致，或补充缺失章节后再重新批改。",
                    "examples": [],
                    "details": [],
                    "grading_failed": False,
                    "unmatched_section": True,
                    "raw_response": "",
                    "grading_rounds": 0,
                }

        # ai_analysis.sections 按启用规则顺序排列（同查询 rules 顺序），便于前端与规则列表对齐
        ordered_gr: Dict[str, Dict] = {}
        _seen_st: Set[str] = set()
        for rule in rules:
            st = rule.section_type
            if st in grading_results and st not in _seen_st:
                ordered_gr[st] = grading_results[st]
                _seen_st.add(st)
        for st, payload in grading_results.items():
            if st not in ordered_gr:
                ordered_gr[st] = payload
        grading_results = ordered_gr

        # 记录批改结果统计信息
        successful_grades = sum(
            1 for result in grading_results.values() if not result.get("grading_failed")
        )
        failed_grades = len(grading_results) - successful_grades

        logger.info(f"批改完成 - 成功: {successful_grades}, 失败: {failed_grades}")

        # 记录每个章节的批改详情
        for section_name, result in grading_results.items():
            deduction = result.get('score_deduction', 0)
            logger.debug(f"章节批改详情 - {section_name}: 扣分={deduction}")

        # Calculate scores
        total_score = 0.0
        detailed_scores = {}

        for section_type, result in grading_results.items():
            if section_type in section_scores:
                max_score = section_scores[section_type]['max_score']
                if result.get('grading_failed'):
                    score = float(max_score)
                    deduction = 0.0
                else:
                    raw_deduction = result.get('score_deduction', 0)
                    deduction = clamp_ai_deduction(raw_deduction, max_score)
                    score = max(0, max_score - deduction)
                
                # 应用评分校准（缩放因子 + 最小扣分率）
                score = _apply_score_calibration(score, max_score)
                deduction = max_score - score

                detailed_scores[section_type] = {
                    'score': score,
                    'max_score': max_score,
                    'weight': 1.0,
                    'deduction': deduction,
                    'reason': result.get('reason', ''),
                    'suggestion': result.get('suggestion', ''),
                    'examples': result.get('examples', []),
                    'details': result.get('details', []),
                    'calibration_applied': settings.GRADING_CALIBRATION_ENABLED,
                }

                total_score += score

        total_score = round(float(total_score), 2)

        # Generate improvement suggestions
        improvement_suggestions = self._generate_improvement_suggestions(detailed_scores)

        ai_analysis_payload = {
            'sections': grading_results,
            'detailed_scores': detailed_scores,
            'matched_sections': matched_sections,
            'section_mapping': llm_matches,
            'metadata': metadata,
        }
        if section_document_order is not None:
            ai_analysis_payload['section_document_order'] = section_document_order

        wall_sec = round(time.perf_counter() - wall_t0, 3)
        ai_analysis_payload['grading_wall_seconds'] = wall_sec
        try:
            logger.info(
                "批改完成 filename=%s grading_wall_seconds=%.3f total_score=%s",
                filename or "",
                wall_sec,
                round(total_score, 2),
            )
        except Exception:
            pass

        return {
            'total_score': round(total_score, 2),
            'detailed_scores': detailed_scores,
            'ai_analysis': ai_analysis_payload,
            'improvement_suggestions': improvement_suggestions,
            'grading_wall_seconds': wall_sec,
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


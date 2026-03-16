"""
章节匹配器
使用大模型进行智能章节标题匹配
"""
import json
from typing import Dict, List, Optional, Tuple
from app.core.llm_integration.client import LLMClient
from app.utils.logger import get_logger

logger = get_logger("section_matcher")


class SectionMatcher:
    """使用大模型进行章节标题智能匹配"""

    def __init__(self, llm_client: Optional[LLMClient] = None):
        self.llm_client = llm_client or LLMClient()

    async def match_sections_with_llm(
        self,
        document_sections: List[str],
        rule_sections: List[str],
        course_name: str = "",
        student_name: str = ""
    ) -> Dict[str, str]:
        """
        使用大模型匹配文档章节和评分规则章节

        Args:
            document_sections: 文档中提取的章节标题列表
            rule_sections: 评分规则中的章节类型列表
            course_name: 课程名称
            student_name: 学生姓名

        Returns:
            匹配结果字典：{文档章节: 规则章节}
        """
        if not document_sections or not rule_sections:
            return {}

        # 构建匹配提示词
        prompt = self._build_matching_prompt(
            document_sections, rule_sections, course_name, student_name
        )

        try:
            # 调用大模型进行匹配
            messages = [{"role": "user", "content": prompt}]
            response = await self.llm_client.call_api(
                messages=messages,
                temperature=0.1  # 较低温度以提高一致性
            )

            # 解析大模型返回的结果
            matches = self._parse_llm_response(response, document_sections, rule_sections)

            logger.info(f"大模型章节匹配结果: {matches}")
            return matches

        except Exception as e:
            logger.error(f"大模型章节匹配失败: {str(e)}")
            # 返回空匹配结果，让系统使用备用匹配逻辑
            return {}

    def _build_matching_prompt(
        self,
        document_sections: List[str],
        rule_sections: List[str],
        course_name: str,
        student_name: str
    ) -> str:
        """构建章节匹配的提示词"""

        prompt = f"""你是一个专业的文档分析助手，需要将文档中的章节标题与评分规则中的标准章节类型进行智能匹配。

任务：请为每个评分规则章节找到最匹配的文档章节标题。

文档信息：
- 课程名称：{course_name}
- 学生姓名：{student_name}

文档中检测到的章节标题：
{chr(10).join(f"- {section}" for section in document_sections)}

评分规则中的标准章节类型：
{chr(10).join(f"- {section}" for section in rule_sections)}

匹配要求：
1. 一个文档章节只能匹配到一个规则章节
2. 一个规则章节可以匹配多个文档章节（取最佳匹配）
3. 优先考虑语义相似性和章节内容的逻辑顺序
4. 考虑学术论文的常见章节结构和命名习惯

请以JSON格式返回匹配结果，格式如下：
{{
    "规则章节名称1": "匹配到的文档章节标题1",
    "规则章节名称2": "匹配到的文档章节标题2",
    等等
}}

说明：
- 键是评分规则中的章节名称
- 值是匹配到的文档章节标题，如果没有找到匹配则为空字符串""
- 只返回规则章节的匹配结果，不要返回其他内容

只返回JSON格式的结果，不要包含其他内容。"""

        return prompt

    def _parse_llm_response(
        self,
        response: str,
        document_sections: List[str],
        rule_sections: List[str]
    ) -> Dict[str, str]:
        """解析大模型的匹配结果"""

        logger.info(f"LLM原始返回内容: \n{response}")  # 显示完整内容用于调试

        try:
            # 尝试提取JSON部分
            json_start = response.find('{')
            json_end = response.rfind('}') + 1

            if json_start == -1 or json_end == 0:
                logger.warning("大模型返回结果中未找到JSON格式内容")
                return {}

            json_content = response[json_start:json_end]
            logger.debug(f"提取的JSON内容: {json_content[:300]}...")

            # 解析JSON
            result = json.loads(json_content)

            if not isinstance(result, dict):
                logger.warning("大模型返回结果格式不正确")
                return {}

            logger.debug(f"解析出的匹配结果: {result}")

            # 验证匹配结果的有效性
            validated_matches = {}

            for rule_section, doc_section in result.items():
                # 检查规则章节是否存在
                if rule_section not in rule_sections:
                    logger.warning(f"匹配结果中的规则章节不存在: {rule_section}")
                    continue

                # 如果文档章节是空字符串，说明没有找到匹配
                if not doc_section or doc_section.strip() == "":
                    logger.info(f"规则章节 '{rule_section}' 没有找到匹配的文档章节")
                    continue

                # 检查文档章节是否存在（直接匹配，不做任何预处理）
                matched_doc_section = None

                # 直接匹配 - 提取的啥送啥，不做任何处理
                if doc_section in document_sections:
                    matched_doc_section = doc_section

                if matched_doc_section is None:
                    logger.warning(f"匹配结果中的文档章节不存在: {doc_section} (对应规则章节: {rule_section})")
                    continue

                validated_matches[matched_doc_section] = rule_section

            logger.info(f"验证通过的匹配结果: {validated_matches}")
            return validated_matches

        except json.JSONDecodeError as e:
            logger.error(f"解析大模型匹配结果失败: {str(e)}")
            logger.debug(f"失败的JSON内容: {json_content[:500] if 'json_content' in locals() else 'N/A'}")
            return {}
        except Exception as e:
            logger.error(f"处理大模型匹配结果时发生错误: {str(e)}")
            return {}

    def get_unmatched_sections(
        self,
        document_sections: List[str],
        matched_sections: Dict[str, str]
    ) -> List[str]:
        """获取未匹配的文档章节"""
        return [section for section in document_sections if section not in matched_sections]

    def get_unused_rules(
        self,
        rule_sections: List[str],
        matched_sections: Dict[str, str]
    ) -> List[str]:
        """获取未使用的评分规则章节"""
        used_rules = set(matched_sections.values())
        return [rule for rule in rule_sections if rule not in used_rules]

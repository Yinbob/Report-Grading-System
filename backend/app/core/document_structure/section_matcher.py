"""
章节匹配器
标准章节名来自评分规则；优先由大模型比对。API 失败、解析为空或部分规则未匹配时，
使用「标题全文一致 / 去空白后一致」回退，避免整批批改因网络中断而失败。
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Set

from app.core.llm_integration.client import LLMClient
from app.core.prompt_config.loader import get_yaml_str
from app.utils.logger import get_logger

logger = get_logger("section_matcher")

_SECTION_MATCH_YAML = Path(__file__).resolve().parent / "prompts" / "section_match.yaml"


class SectionMatcher:
    """标准章节（规则）与文档章节标题匹配（LLM + 失败时标题精确回退）"""

    def __init__(self, llm_client: Optional[LLMClient] = None):
        self.llm_client = llm_client or LLMClient()

    @staticmethod
    def _normalize_heading_key(s: str) -> str:
        return re.sub(r"\s+", "", (s or "").strip())

    @staticmethod
    def _doc_heading_extends_rule(doc: str, rule: str) -> bool:
        """
        文档标题是否对应某条规则章节名：全等，或以规则名为前缀且紧跟括注/冒号等（作业稿常见「参考文献（至少10篇）」）。
        """
        if not doc or not rule:
            return False
        if doc == rule:
            return True
        if not doc.startswith(rule):
            return False
        if len(doc) <= len(rule):
            return False
        first_extra = doc[len(rule) : len(rule) + 1]
        return first_extra in ("（", "(", "：", ":", "【", "[", "—", "-")

    @classmethod
    def fallback_heading_match(
        cls, document_sections: List[str], rule_sections: List[str]
    ) -> Dict[str, str]:
        """
        {文档标题: 规则章节名}；每个文档键、每个规则值至多使用一次。
        对每条规则在剩余文档中选「能匹配该规则的最长标题」，避免文末短标题覆盖带括注的正文标题。
        再对仍未匹配的规则做去空白后全等匹配。
        """
        std = cls.unique_standard_sections(rule_sections)
        docs = list(document_sections)
        out: Dict[str, str] = {}
        used_docs: Set[str] = set()

        for rule in std:
            cands = [
                d
                for d in docs
                if d not in used_docs and cls._doc_heading_extends_rule(d, rule)
            ]
            if not cands:
                continue
            best = max(cands, key=lambda d: (len(d), d))
            out[best] = rule
            used_docs.add(best)

        satisfied_rules = set(out.values())
        for rule in std:
            if rule in satisfied_rules:
                continue
            nr = cls._normalize_heading_key(rule)
            if not nr:
                continue
            for doc in docs:
                if doc in used_docs:
                    continue
                if cls._normalize_heading_key(doc) == nr:
                    out[doc] = rule
                    used_docs.add(doc)
                    satisfied_rules.add(rule)
                    break

        if out:
            logger.info("章节匹配：标题回退映射 %s 条: %s", len(out), out)
        return out

    @classmethod
    def collapse_to_longest_heading_per_rule(
        cls,
        matches: Dict[str, str],
        document_sections: List[str],
        rule_sections: List[str],
    ) -> Dict[str, str]:
        """
        每条规则只保留「能匹配该规则的最长文档标题」一条映射。
        解决 LLM 同时把「应用案例及分析（至少2个）」与文末「应用案例及分析」
        指到同一规则时，短标题未被删除导致正文被截成百余字的问题。
        """
        std = cls.unique_standard_sections(rule_sections)
        m = dict(matches)
        doc_names = list(document_sections)
        for R in std:
            cands = [d for d in doc_names if cls._doc_heading_extends_rule(d, R)]
            if not cands:
                continue
            best = max(cands, key=lambda d: (len(d), d))
            assigned = [d for d, r in m.items() if r == R]
            if not assigned:
                continue
            if best in m and m[best] != R:
                continue
            for d in list(assigned):
                if d != best:
                    del m[d]
            m[best] = R
        return m

    @staticmethod
    def unique_standard_sections(rule_sections: List[str]) -> List[str]:
        """保留顺序去重，作为「标准章节」唯一列表"""
        seen: Set[str] = set()
        out: List[str] = []
        for s in rule_sections:
            if s not in seen:
                seen.add(s)
                out.append(s)
        return out

    async def match_sections(
        self,
        document_sections: List[str],
        rule_sections: List[str],
        course_name: str = "",
        student_name: str = "",
    ) -> Dict[str, str]:
        """
        以规则中的标准章节名为准，与文档标题列表由大模型匹配。
        模型判定无对应标题时保持空映射；不在此处用模糊匹配等方式补配。

        Returns:
            {文档章节标题: 标准章节名}；每个文档键至多出现一次。
        """
        std = self.unique_standard_sections(rule_sections)
        if not document_sections or not std:
            return {}

        logger.info(
            f"章节匹配：标准章节(去重) {len(std)} 个，文档抽取标题 {len(document_sections)} 个（仅 LLM，不启发式补缺）"
        )

        doc_to_rule: Dict[str, str] = {}
        try:
            prompt = self._build_matching_prompt(
                document_sections, std, course_name, student_name
            )
            messages = [{"role": "user", "content": prompt}]
            response = await self.llm_client.call_api(
                messages=messages,
                temperature=0.1,
            )
            doc_to_rule = self._parse_llm_response(response, document_sections, std)
        except Exception as e:
            logger.error(f"大模型章节匹配失败: {str(e)}")

        if not doc_to_rule:
            doc_to_rule = self.fallback_heading_match(document_sections, std)
        else:
            used_rules = set(doc_to_rule.values())
            if len(used_rules) < len(std):
                fb = self.fallback_heading_match(document_sections, std)
                for doc, rule in fb.items():
                    if rule in used_rules:
                        continue
                    if doc in doc_to_rule:
                        continue
                    doc_to_rule[doc] = rule
                    used_rules.add(rule)
        doc_to_rule = self.collapse_to_longest_heading_per_rule(
            doc_to_rule, document_sections, std
        )
        return doc_to_rule

    async def match_sections_with_llm(
        self,
        document_sections: List[str],
        rule_sections: List[str],
        course_name: str = "",
        student_name: str = "",
    ) -> Dict[str, str]:
        """兼容旧调用名，与 match_sections 相同（仅 LLM）。"""
        return await self.match_sections(
            document_sections, rule_sections, course_name, student_name
        )

    def _build_matching_prompt(
        self,
        document_sections: List[str],
        rule_sections: List[str],
        course_name: str,
        student_name: str,
    ) -> str:
        tpl = get_yaml_str(_SECTION_MATCH_YAML, "matching_template")
        return tpl.format(
            course_name=course_name or "",
            student_name=student_name or "",
            document_sections_bullets="\n".join(
                f"- {section}" for section in document_sections
            ),
            rule_sections_bullets="\n".join(
                f"- {section}" for section in rule_sections
            ),
            rule_count=len(rule_sections),
        )

    def _parse_llm_response(
        self,
        response: str,
        document_sections: List[str],
        rule_sections: List[str],
    ) -> Dict[str, str]:
        """解析 LLM 返回：键必须为标准章节名；转为 {文档标题: 标准章节名}。"""
        logger.info(f"LLM原始返回内容: \n{response}")

        doc_set = set(document_sections)
        n_std = len(rule_sections)

        try:
            json_start = response.find("{")
            json_end = response.rfind("}") + 1
            if json_start == -1 or json_end == 0:
                logger.warning("大模型返回结果中未找到JSON格式内容")
                return {}

            json_content = response[json_start:json_end]
            logger.debug(f"提取的JSON内容: {json_content[:300]}...")

            result = json.loads(json_content)
            if not isinstance(result, dict):
                logger.warning("大模型返回结果格式不正确")
                return {}

            extra_keys = set(result.keys()) - set(rule_sections)
            if extra_keys:
                logger.warning(
                    f"匹配 JSON 含标准章节列表外的键（已忽略；合法键仅来自标准列表，数量不超过 {n_std}）: {extra_keys}"
                )

            validated_matches: Dict[str, str] = {}

            for rule_section in rule_sections:
                doc_val = result.get(rule_section)
                if doc_val is None:
                    continue

                if isinstance(doc_val, str):
                    doc_list = [doc_val] if doc_val.strip() else []
                elif isinstance(doc_val, list):
                    doc_list = [d for d in doc_val if isinstance(d, str) and d.strip()]
                else:
                    logger.warning(
                        f"规则章节 '{rule_section}' 的匹配值类型无效: {type(doc_val).__name__}"
                    )
                    continue

                if not doc_list:
                    continue

                for doc_section in doc_list:
                    if doc_section not in doc_set:
                        logger.warning(
                            f"匹配结果中的文档章节不在抽取列表中: {doc_section} (标准: {rule_section})"
                        )
                        continue
                    if doc_section in validated_matches:
                        logger.warning(
                            f"文档章节 '{doc_section}' 已被标准 '{validated_matches[doc_section]}' 占用，"
                            f"忽略标准 '{rule_section}' 的重复分配"
                        )
                        continue
                    validated_matches[doc_section] = rule_section

            logger.info(f"验证通过的匹配结果: {validated_matches}")
            return validated_matches

        except json.JSONDecodeError as e:
            logger.error(f"解析大模型匹配结果失败: {str(e)}")
            return {}
        except Exception as e:
            logger.error(f"处理大模型匹配结果时发生错误: {str(e)}")
            return {}

    def get_unmatched_sections(
        self,
        document_sections: List[str],
        matched_sections: Dict[str, str],
    ) -> List[str]:
        return [section for section in document_sections if section not in matched_sections]

    def get_unused_rules(
        self,
        rule_sections: List[str],
        matched_sections: Dict[str, str],
    ) -> List[str]:
        used_rules = set(matched_sections.values())
        return [rule for rule in rule_sections if rule not in used_rules]

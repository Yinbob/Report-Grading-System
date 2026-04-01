"""
LLM API client for integrating with various LLM providers
"""
import asyncio
import json
import httpx
from typing import Dict, Optional, List
from app.config import settings
from app.core.llm_integration.prompt_loader import get_grading_flow_template, get_prompt
from app.utils.logger import get_logger

logger = get_logger("llm_client")
console_logger = get_logger()

_MAX_LOG_CONTENT_LEN = 8000


def _format_messages_for_log(messages: List[Dict], max_len: int = _MAX_LOG_CONTENT_LEN) -> str:
    parts = []
    for i, m in enumerate(messages):
        role = m.get("role", "unknown")
        content = m.get("content", "")
        if not isinstance(content, str):
            content = str(content)
        if len(content) > max_len:
            content = content[:max_len] + f"\n...(已截断，共 {len(content)} 字符)"
        parts.append(f"--- message[{i}] role={role} ---\n{content}")
    return "\n".join(parts)


class LLMClient:
    """Unified LLM client interface"""
    
    def __init__(self, api_key: Optional[str] = None, api_base: Optional[str] = None,
                 model: Optional[str] = None, timeout: Optional[int] = None,
                 max_retries: Optional[int] = None, max_tokens: Optional[int] = None,
                 request_interval_seconds: Optional[float] = None):
        """
        Initialize LLM client with optional custom configuration.
        If not provided, falls back to settings.
        """
        self.api_key = api_key if api_key else settings.LLM_API_KEY
        self.api_base = api_base if api_base else settings.LLM_API_BASE
        self.model = model if model else settings.LLM_MODEL
        self.timeout = timeout if timeout is not None else settings.LLM_TIMEOUT
        self.max_retries = max_retries if max_retries is not None else settings.LLM_MAX_RETRIES
        self.max_tokens = max_tokens if max_tokens is not None else getattr(settings, "LLM_MAX_TOKENS", 4096)
        self.request_interval_seconds = request_interval_seconds
    
    def _build_prompt(self, template: str, **kwargs) -> str:
        """Build prompt from template with variables (enhanced)"""
        import re
        prompt = template

        # 支持 {{variable}} 格式 - 使用字符串替换避免正则表达式转义问题
        for key, value in kwargs.items():
            str_value = str(value)
            # 替换 {{key}} 格式
            prompt = prompt.replace(f'{{{{{key}}}}}', str_value)
            # 替换 {key} 格式（向后兼容）
            prompt = prompt.replace(f'{{{key}}}', str_value)

        # 处理未定义的变量，保留原样或替换为空
        # 移除未定义的 {{variable}} 占位符
        prompt = re.sub(r'\{\{[\w_]+\}\}', '', prompt).strip()
        return prompt

    def _get_system_prompt(self) -> str:
        return get_prompt("grade_v1")

    def _get_judge_system_prompt(self) -> str:
        return get_prompt("judge")

    def _is_valid_grading_output(self, data: Dict, max_score: float) -> bool:
        if not isinstance(data, dict):
            return False

        score = data.get("score_deduction")
        if not isinstance(score, (int, float)):
            return False
        if score < 0 or score > max_score:
            return False

        def _as_text(v) -> str:
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                parts = [str(x).strip() for x in v if str(x).strip()]
                return "; ".join(parts)
            if v is None:
                return ""
            return str(v)

        reason_text = _as_text(data.get("reason")).strip()
        suggestion_text = _as_text(data.get("suggestion")).strip()

        # 形式审查场景：允许“扣分=0”时输出极简甚至空 reason/suggestion，避免被误判为失败。
        # 但扣分>0 时，必须有足够明确的扣分依据与可执行建议。
        if float(score) > 0:
            if len(reason_text) < 3:
                return False
            if len(suggestion_text) < 2:
                return False
        else:
            # score=0 时允许 reason/suggestion 为空（有些模板会输出空数组/空串）
            pass

        confidence = data.get("confidence")
        if confidence is not None:
            if not isinstance(confidence, (int, float)):
                return False
            if confidence < 0 or confidence > 1:
                return False

        return True

    def _build_refine_prompt(
        self,
        original_user_prompt: str,
        section_content: str,
        last_output: str,
        target_hints: Optional[Dict] = None,
    ) -> str:
        missing_items = []
        uncertain_items = []
        suggestion_for_review = None
        if isinstance(target_hints, dict):
            missing_items = target_hints.get("missing_items") or []
            uncertain_items = target_hints.get("uncertain_items") or []
            suggestion_for_review = target_hints.get("suggestion_for_review", None)

        def _to_bullets(items):
            if not isinstance(items, list):
                return ""
            cleaned = [str(x).strip() for x in items if str(x).strip()]
            return "\n".join([f"- {x}" for x in cleaned])

        missing_bullets = _to_bullets(missing_items)
        uncertain_bullets = _to_bullets(uncertain_items)
        suggestion_for_review_line = (
            f"\n人工复核提示：{suggestion_for_review}\n"
            if isinstance(suggestion_for_review, str) and suggestion_for_review.strip()
            else ""
        )

        targeted_block = f"""缺失/遗漏项：
{missing_bullets or "-（未提供）"}
不确定项：
{uncertain_bullets or "-（未提供）"}
{suggestion_for_review_line}
"""

        tpl = get_grading_flow_template("refine_user_template")
        return (
            tpl.replace("__LAST_OUTPUT__", last_output)
            .replace("__TARGETED_BLOCK__", targeted_block)
        )

    def _build_judge_prompt(
        self,
        original_user_prompt: str,
        section_content: str,
        grading_output_text: str,
        max_score: float,
    ) -> str:
        tpl = get_grading_flow_template("judge_user_template")
        return (
            tpl.replace("__ORIGINAL_USER_PROMPT__", original_user_prompt)
            .replace("__SECTION_CONTENT__", section_content)
            .replace("__GRADING_OUTPUT_TEXT__", grading_output_text)
            .replace("__MAX_SCORE__", str(max_score))
        )

    def _parse_grading_response(self, response_text: str) -> Optional[Dict]:
        try:
            json_start = response_text.find('{')
            json_end = response_text.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = response_text[json_start:json_end]
                return json.loads(json_str)
        except json.JSONDecodeError:
            pass

        try:
            import re
            json_block_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
            match = re.search(json_block_pattern, response_text, re.DOTALL)
            if match:
                json_str = match.group(1)
                return json.loads(json_str)
        except (json.JSONDecodeError, AttributeError):
            pass

        return None
    
    async def _call_api(self, messages: List[Dict], temperature: float = 0.7) -> Optional[str]:
        """Call LLM API"""
        # Check if API key is configured
        if not self.api_key:
            raise Exception(
                "LLM API Key 未配置。请在 backend/.env 文件中设置 LLM_API_KEY，"
                "或设置环境变量 LLM_API_KEY。"
                "例如：LLM_API_KEY=sk-your-api-key-here"
            )
        
        # Determine API provider type and format
        api_base_lower = self.api_base.lower()
        is_full_url = "/chat/completions" in self.api_base
        
        # Smart detection of API provider based on URL patterns
        # Providers that don't use "Bearer" prefix:
        no_bearer_providers = [
            "bigmodel.cn", "zhipu",  # 智谱AI
            "qianwen", "dashscope", "aliyun",  # 阿里云通义千问
        ]
        
        use_bearer = True
        for provider in no_bearer_providers:
            if provider in api_base_lower:
                use_bearer = False
                break
        
        # Determine Authorization header format
        if use_bearer:
            # Most providers (OpenAI, DeepSeek, etc.): Use Bearer prefix
            auth_header = f"Bearer {self.api_key}"
        else:
            # Some providers (ZhipuAI, etc.): Just the API key
            auth_header = self.api_key
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": auth_header
        }
        
        data = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": self.max_tokens,
        }
        
        # Build URL: Smart detection based on URL structure
        if is_full_url:
            # User provided complete URL - use it directly
            url = self.api_base
        else:
            api_base_clean = self.api_base.rstrip('/')
            
            # Detect API version from URL path
            # Check if URL already contains a version path (v1, v2, v3, v4, etc.)
            import re
            version_match = re.search(r'/v(\d+)', api_base_clean)
            
            if version_match:
                # URL already has version, just append /chat/completions
                url = f"{api_base_clean}/chat/completions"
            elif "bigmodel.cn" in api_base_lower or "zhipu" in api_base_lower:
                # ZhipuAI: default to v4
                url = f"{api_base_clean}/v4/chat/completions"
            elif "dashscope" in api_base_lower or "qianwen" in api_base_lower:
                # Alibaba Cloud: default to v1
                url = f"{api_base_clean}/v1/chat/completions"
            else:
                # Default: OpenAI-compatible format (v1)
                url = f"{api_base_clean}/v1/chat/completions"
        
        # 大模型调用日志（INFO 便于调试）
        console_logger.info(
            "[LLM] 请求 -> model=%s url=%s messages=%d temperature=%.2f max_tokens=%s",
            self.model, url, len(messages), temperature, self.max_tokens
        )
        console_logger.info("[LLM] 模型输入:\n%s", _format_messages_for_log(messages))
        
        for attempt in range(self.max_retries):
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(url, headers=headers, json=data)
                    response.raise_for_status()
                    result = response.json()
                    if not isinstance(result, dict) or "choices" not in result or not result["choices"]:
                        logger.warning("[LLM] 响应格式异常: choices 为空或缺失")
                        return None
                    msg = result["choices"][0].get("message") if result["choices"] else None
                    content = msg.get("content") if isinstance(msg, dict) else None
                    if content is None:
                        return None
                    out = (content or "").strip() or None
                    if out is not None:
                        out_preview = out if len(out) <= _MAX_LOG_CONTENT_LEN else (
                            out[:_MAX_LOG_CONTENT_LEN] + f"\n...(已截断，共 {len(out)} 字符)"
                        )
                        console_logger.info("[LLM] 模型输出 (长度=%d 字符):\n%s", len(out), out_preview)
                    return out
            except httpx.HTTPStatusError as e:
                # Provide more detailed error information
                error_detail = f"HTTP {e.response.status_code}"
                try:
                    error_body = e.response.json()
                    if "message" in error_body:
                        error_detail += f": {error_body['message']}"
                    elif "error" in error_body:
                        if isinstance(error_body['error'], dict):
                            error_detail += f": {error_body['error'].get('message', str(error_body['error']))}"
                        else:
                            error_detail += f": {error_body['error']}"
                except Exception:
                    error_detail += f": {e.response.text[:200]}"
                
                # 对于429错误（速率限制），使用更长等待并优先使用服务端 Retry-After
                if e.response.status_code == 429:
                    retry_after = e.response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait_time = int(retry_after)
                        except ValueError:
                            wait_time = 15 * (attempt + 1)
                    else:
                        wait_time = 15 * (attempt + 1)  # 无 Retry-After 时 15、30、45 秒
                    logger.warning(
                        f"[LLM] 失败 (尝试 {attempt + 1}/{self.max_retries}): {error_detail}，等待 {wait_time} 秒后重试",
                        extra={"attempt": attempt + 1, "max_retries": self.max_retries, "url": url}
                    )
                    import asyncio
                    await asyncio.sleep(wait_time)
                else:
                    logger.warning(
                        f"[LLM] 失败 (尝试 {attempt + 1}/{self.max_retries}): {error_detail}",
                        extra={"attempt": attempt + 1, "max_retries": self.max_retries, "url": url}
                    )
                    # 其他错误也稍作等待
                    import asyncio
                    await asyncio.sleep(1)
                
                if attempt == self.max_retries - 1:
                    raise Exception(f"LLM API call failed after {self.max_retries} attempts: {error_detail}")
                continue
            except Exception as e:
                logger.warning(
                    f"[LLM] 异常 (尝试 {attempt + 1}/{self.max_retries}): {str(e)}",
                    extra={"attempt": attempt + 1, "max_retries": self.max_retries},
                    exc_info=True
                )
                if attempt == self.max_retries - 1:
                    raise Exception(f"LLM API call failed after {self.max_retries} attempts: {str(e)}")
                continue
        
        return None

    async def call_api(self, messages: List[Dict], temperature: float = 0.7) -> Optional[str]:
        """Public API for calling LLM (used by section_matcher etc.)."""
        return await self._call_api(messages, temperature)

    def _finalize_grading_result(
        self, final_result: Optional[Dict], raw_resp: Optional[str], grading_attempts: int
    ) -> Dict:
        if final_result is None:
            final_result = {
                "score_deduction": 0,
                "reason": "无法解析模型输出",
                "suggestion": "",
                "confidence": 0.5,
                "examples": [],
                "details": [],
                "grading_failed": True,
            }

        required_fields = {
            "score_deduction": 0,
            "reason": "",
            "suggestion": "",
            "confidence": 0.5,
            "examples": [],
            "details": [],
        }
        for k, v in required_fields.items():
            if k not in final_result:
                final_result[k] = v

        final_result["raw_response"] = raw_resp or ""
        final_result["refine_attempts"] = grading_attempts
        return final_result

    def _compose_grading_user_prompt(self, prompt_template: str, section_content: str, **kwargs) -> str:
        prompt = self._build_prompt(
            prompt_template,
            section_content=section_content,
            **kwargs,
        )
        has_section_content_placeholder = (
            "{{section_content}}" in prompt_template
            or "{section_content}" in prompt_template
        )
        if not has_section_content_placeholder and section_content:
            logger.debug("Prompt模板中未找到章节内容占位符，自动将章节内容添加到prompt末尾")
            prompt = f"{prompt}\n\n请批改以下章节内容：\n\n{section_content}"
        return prompt

    async def grade_section(
        self,
        prompt_template: str,
        section_content: str,
        **kwargs
    ) -> Dict:
        """
        章节批改（两模型流程版）：
        - 模型1：根据评分标准对章节输出评分 JSON
        - 模型2（judge）：只审核模型1输出是否需要重评（决定是否触发模型1重评分）
        - 最大总 LLM 调用次数由 settings.GRADE_SECTION_MAX_REFINE_ATTEMPTS 控制（默认 3）
        """
        section_type = kwargs.get("section_type", "未知章节")
        logger.debug(f"准备批改章节: {section_type}, 内容长度: {len(section_content)} 字符")

        # 1) 生成原始 user prompt（评分标准）
        prompt = self._compose_grading_user_prompt(prompt_template, section_content, **kwargs)

        system_prompt_judge = self._get_judge_system_prompt()  # 模型2：输出审核

        max_total_calls_cfg = int(getattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 3) or 0)
        max_total_calls = max(1, max_total_calls_cfg)
        max_score = float(kwargs.get("max_score", 10.0) or 10.0)

        grading_call_count = 0  # 只统计“文档评分”的模型1调用次数（1 或 2）
        result = None
        response_text = None

        # 2) 模型1：初次评分
        logger.info("章节批改：section=%s call=%d/%d phase=grade1(模型1)", section_type, 1, max_total_calls)
        # 仅使用 user prompt（prompt_template 自包含），避免 system 与 user 角色冲突
        messages_grade1 = [
            {"role": "user", "content": prompt},
        ]
        response_text1 = await self._call_api(messages_grade1, temperature=0.3)
        if not response_text1:
            raise Exception("Empty response from LLM")

        grading_call_count = 1
        response_text = response_text1

        parsed_json1 = self._parse_grading_response(response_text1)
        if parsed_json1 is not None:
            result = self._extract_grading_info_from_json(parsed_json1, response_text1)
        else:
            result = self._extract_grading_info_from_text(response_text1)

        base_valid_1 = False
        if result is not None:
            base_valid_1 = self._is_valid_grading_output(result, max_score)
            result["grading_failed"] = not base_valid_1

        # 3) 若没额度做 judge 或 refine，则直接返回（保留 grading_failed/confidence）
        if max_total_calls == 1:
            result = self._finalize_grading_result(result, response_text1, grading_call_count)
            console_logger.info(
                "[LLM] 章节批改完成: %s, 扣分: %s, 置信度: %s",
                section_type,
                result.get("score_deduction", 0),
                result.get("confidence", 0.5),
            )
            return result

        # 4) 若初次结果就不满足基本质量要求：不走 judge，直接做一次定向修正（占用下一个模型1调用）
        if not base_valid_1:
            if max_total_calls >= 2:
                logger.info("章节批改：section=%s call=2/%d phase=refine(模型1基于兜底)", section_type, max_total_calls)
                refine_hints = {
                    "missing_items": ["JSON/字段不完整或质量不达标"],
                    "uncertain_items": [],
                    "suggestion_for_review": "请补全 JSON 字段，并让 reason/suggestion 更具体。",
                }
                user_content2 = self._build_refine_prompt(
                    prompt,
                    section_content,
                    response_text1,
                    target_hints=refine_hints,
                )
                messages_grade2 = [
                    {"role": "user", "content": user_content2},
                ]
                response_text2 = await self._call_api(messages_grade2, temperature=0.3)
                if response_text2:
                    grading_call_count = 2
                    response_text = response_text2
                    parsed_json2 = self._parse_grading_response(response_text2)
                    if parsed_json2 is not None:
                        result = self._extract_grading_info_from_json(parsed_json2, response_text2)
                    else:
                        result = self._extract_grading_info_from_text(response_text2)
                    base_valid_2 = bool(result) and self._is_valid_grading_output(result, max_score)
                    result = self._finalize_grading_result(result, response_text2, grading_call_count)
                    result["grading_failed"] = not base_valid_2
                else:
                    result = self._finalize_grading_result(result, response_text1, grading_call_count)
            else:
                result = self._finalize_grading_result(result, response_text1, grading_call_count)

            console_logger.info(
                "[LLM] 章节批改完成: %s, 扣分: %s, 置信度: %s",
                section_type,
                result.get("score_deduction", 0),
                result.get("confidence", 0.5),
            )
            return result

        # 5) 初次结果基本合格：走 judge 决定是否需要重评
        # 注意：模型2仅审核是否需要重评分；真正的重评分仍由模型1完成
        judge_needed = False
        judge_severity = "medium"
        judge_missing_items = []
        judge_uncertain_items = []
        judge_suggestion_for_review = None
        refine_trigger = None

        if max_total_calls >= 2:
            logger.info("章节批改：section=%s call=2/%d phase=judge(模型2)", section_type, max_total_calls)
            judge_user_prompt = self._build_judge_prompt(
                original_user_prompt=prompt,
                section_content=section_content,
                grading_output_text=response_text1,
                max_score=max_score,
            )
            messages_judge = [
                {"role": "system", "content": system_prompt_judge},
                {"role": "user", "content": judge_user_prompt},
            ]
            judge_text = await self._call_api(messages_judge, temperature=0.2)
            parsed_judge = self._parse_grading_response(judge_text or "") if judge_text else None

            if isinstance(parsed_judge, dict):
                judge_needed = bool(parsed_judge.get("need_refine", False))
                judge_severity = parsed_judge.get("severity", "medium") or "medium"
                judge_missing_items = parsed_judge.get("missing_items") or []
                judge_uncertain_items = parsed_judge.get("uncertain_items") or []
                judge_suggestion_for_review = parsed_judge.get("suggestion_for_review", None)

                refine_trigger = {
                    "source": "judge",
                    "need_refine": judge_needed,
                    "severity": judge_severity,
                    "missing_items": judge_missing_items,
                    "uncertain_items": judge_uncertain_items,
                    "suggestion_for_review": judge_suggestion_for_review,
                }

        # 若 judge_needed=true 但缺失/不确定项为空，则判定为“轻微问题/不必重评”
        if judge_needed and not (judge_missing_items or judge_uncertain_items):
            judge_needed = False
            judge_severity = "low"

        # 若 judge 认为需要重评，但没有额度发起第二次评分：用于表达“仍不确定/需复核”
        if judge_needed and judge_severity in ("high", "medium") and max_total_calls == 2:
            result = self._finalize_grading_result(result, response_text1, grading_call_count)
            if judge_severity == "high":
                result["grading_failed"] = True
                result["confidence"] = min(float(result.get("confidence", 0.5) or 0.5), 0.4)
            else:
                result["grading_failed"] = False
                result["confidence"] = min(float(result.get("confidence", 0.5) or 0.5), 0.7)
            if judge_suggestion_for_review:
                result["reason"] = (result.get("reason", "") or "") + f"；judge 指出仍需复核：{judge_suggestion_for_review}"
            if refine_trigger:
                result["refine_trigger"] = refine_trigger
            result["refine_improved"] = False
            return result

        # 6) 有额度且 judge 需要：模型1再评分一次（第三个调用）
        if judge_needed and judge_severity in ("medium", "high") and max_total_calls >= 3:
            logger.info("章节批改：section=%s call=3/%d phase=refine(模型1, judge触发)", section_type, max_total_calls)
            result_before_refine = dict(result) if isinstance(result, dict) else result

            refine_hints = {
                "missing_items": judge_missing_items,
                "uncertain_items": judge_uncertain_items,
                "suggestion_for_review": judge_suggestion_for_review,
            }
            user_content3 = self._build_refine_prompt(
                prompt,
                section_content,
                response_text1,
                target_hints=refine_hints,
            )
            messages_grade2 = [
                {"role": "user", "content": user_content3},
            ]
            response_text2 = await self._call_api(messages_grade2, temperature=0.3)
            if not response_text2:
                result = self._finalize_grading_result(result, response_text1, grading_call_count)
                result["grading_failed"] = True
                return result

            grading_call_count = 2
            response_text = response_text2
            parsed_json2 = self._parse_grading_response(response_text2)
            if parsed_json2 is not None:
                result = self._extract_grading_info_from_json(parsed_json2, response_text2)
            else:
                result = self._extract_grading_info_from_text(response_text2)

            base_valid_2 = bool(result) and self._is_valid_grading_output(result, max_score)
            if not base_valid_2:
                # 保留上一轮“较可靠”的字段，避免重评输出把关键内容覆盖为空/过短
                final_result = self._finalize_grading_result(result_before_refine, response_text1, grading_call_count)
                final_result["grading_failed"] = True
                if judge_suggestion_for_review:
                    final_result["reason"] = (final_result.get("reason", "") or "") + "；迭代后仍不满足基本质量要求，建议人工复核。"
                if refine_trigger:
                    final_result["refine_trigger"] = refine_trigger
                final_result["refine_improved"] = False
                return final_result

            final_result = self._finalize_grading_result(result, response_text2, grading_call_count)
            final_result["grading_failed"] = False
            final_result["refine_improved"] = True
            if refine_trigger:
                final_result["refine_trigger"] = refine_trigger
            return final_result

        # judge_severity=low：不重评，但降低 confidence 并附带复核提示
        if judge_needed and judge_severity == "low":
            result = self._finalize_grading_result(result, response_text1, grading_call_count)
            result["confidence"] = min(float(result.get("confidence", 0.5) or 0.5), 0.7)
            if judge_suggestion_for_review:
                result["reason"] = (result.get("reason", "") or "") + f"；judge 建议：{judge_suggestion_for_review}"
            if refine_trigger:
                result["refine_trigger"] = refine_trigger
            result["refine_improved"] = False
            return result

        # judge_needed=false 或 judge不触发：直接返回
        result = self._finalize_grading_result(result, response_text1, grading_call_count)
        if refine_trigger:
            result["refine_trigger"] = refine_trigger
            result["refine_improved"] = False
        return result
    
    def _extract_grading_info_from_json(self, json_data: Dict, raw_text: str = "") -> Dict:
        """
        从JSON数据中提取评分信息
        支持多种JSON格式和字段名
        """
        import re
        
        result = {
            "score_deduction": 0,
            "reason": "",
            "suggestion": "",
            "confidence": 0.5,
            "examples": [],
            "details": [],
        }
        
        # 递归查找嵌套字典中的值
        def find_value(data, possible_keys):
            """在字典中查找可能的键值"""
            if isinstance(data, dict):
                for key, value in data.items():
                    # 检查键名是否匹配
                    key_lower = str(key).lower()
                    for possible_key in possible_keys:
                        if possible_key.lower() in key_lower or key_lower in possible_key.lower():
                            return value
                    # 递归查找嵌套字典
                    if isinstance(value, (dict, list)):
                        found = find_value(value, possible_keys)
                        if found is not None:
                            return found
            elif isinstance(data, list):
                for item in data:
                    found = find_value(item, possible_keys)
                    if found is not None:
                        return found
            return None
        
        # 提取扣分信息
        # 可能的字段名：扣分、扣分情况、扣分原因、总分扣分、扣分理由、扣分说明、扣分点等
        deduction_keys = [
            "扣分", "扣分情况", "扣分原因", "总分扣分", "扣分理由", "扣分说明",
            "score_deduction", "deduction", "扣分点", "扣分项", "扣分详情"
        ]
        
        deduction_value = find_value(json_data, deduction_keys)
        if deduction_value is not None:
            # 处理不同类型的值
            if isinstance(deduction_value, (int, float)):
                result["score_deduction"] = float(deduction_value)
            elif isinstance(deduction_value, str):
                # 从字符串中提取数字，如"扣5分"、"5分"、"扣3分"等
                match = re.search(r'(\d+(?:\.\d+)?)', str(deduction_value))
                if match:
                    result["score_deduction"] = float(match.group(1))
                # 如果字符串本身就是数字
                try:
                    result["score_deduction"] = float(deduction_value)
                except ValueError:
                    pass
        
        # 如果扣分信息在嵌套结构中（如扣分原因数组）
        if result["score_deduction"] == 0:
            # 查找"扣分原因"数组，累加所有扣分
            deduction_reasons = find_value(json_data, ["扣分原因", "扣分点", "扣分项"])
            if isinstance(deduction_reasons, list):
                total_deduction = 0
                for item in deduction_reasons:
                    if isinstance(item, dict):
                        # 查找每个项目中的扣分值
                        item_deduction = find_value(item, ["扣分", "扣分值", "分数"])
                        if item_deduction:
                            if isinstance(item_deduction, (int, float)):
                                total_deduction += float(item_deduction)
                            elif isinstance(item_deduction, str):
                                match = re.search(r'(\d+(?:\.\d+)?)', str(item_deduction))
                                if match:
                                    total_deduction += float(match.group(1))
                if total_deduction > 0:
                    result["score_deduction"] = total_deduction
        
        # 提取原因信息
        reason_keys = [
            "原因", "扣分原因", "扣分理由", "理由", "问题", "不足", 
            "reason", "feedback", "反馈", "分析结果", "检查结果", "说明", "扣分说明"
        ]
        reason_value = find_value(json_data, reason_keys)
        if reason_value is not None:
            if isinstance(reason_value, str):
                result["reason"] = reason_value
            elif isinstance(reason_value, dict):
                # 如果是字典，尝试提取所有文本内容
                reason_parts = []
                for key, value in reason_value.items():
                    if isinstance(value, str):
                        reason_parts.append(f"{key}: {value}")
                result["reason"] = "; ".join(reason_parts)
            elif isinstance(reason_value, list):
                # 如果是列表，连接所有字符串元素
                reason_parts = [str(item) for item in reason_value if isinstance(item, str)]
                if reason_parts:
                    result["reason"] = "; ".join(reason_parts)
        
        # 提取建议信息
        suggestion_keys = [
            "建议", "改进建议", "改进", "suggestion", "recommendation", "意见"
        ]
        suggestion_value = find_value(json_data, suggestion_keys)
        if suggestion_value is not None:
            if isinstance(suggestion_value, str):
                result["suggestion"] = suggestion_value
            elif isinstance(suggestion_value, list):
                suggestion_parts = [str(item) for item in suggestion_value if isinstance(item, str)]
                if suggestion_parts:
                    result["suggestion"] = "; ".join(suggestion_parts)
        
        # 如果原因为空，尝试从"反馈"或"检查结果"中提取
        if not result["reason"]:
            feedback_value = find_value(json_data, ["反馈", "feedback", "检查结果", "分析结果"])
            if feedback_value:
                if isinstance(feedback_value, str):
                    result["reason"] = feedback_value
                elif isinstance(feedback_value, dict):
                    # 提取字典中的所有值作为原因
                    reason_parts = []
                    for key, value in feedback_value.items():
                        if isinstance(value, str):
                            reason_parts.append(f"{key}: {value}")
                    if reason_parts:
                        result["reason"] = "; ".join(reason_parts)
        
        # 如果扣分仍然为0，但从原因中可以看出有扣分，尝试从原因文本中提取
        if result["score_deduction"] == 0 and result["reason"]:
            # 使用文本提取方法从原因中提取扣分
            match = re.search(r'扣[：:，,。.\s]*(\d+(?:\.\d+)?)分', result["reason"])
            if match:
                result["score_deduction"] = float(match.group(1))

        raw_details = json_data.get("details")
        if isinstance(raw_details, list):
            result["details"] = raw_details
        else:
            result["details"] = []

        if result["score_deduction"] == 0 and result["details"]:
            total_d = 0.0
            for item in result["details"]:
                if not isinstance(item, dict):
                    continue
                item_d = None
                for key in ("deduction", "扣分", "score_deduction", "扣分值"):
                    v = item.get(key)
                    if isinstance(v, (int, float)):
                        item_d = float(v)
                        break
                    if isinstance(v, str):
                        m = re.search(r"(\d+(?:\.\d+)?)", str(v))
                        if m:
                            item_d = float(m.group(1))
                            break
                if item_d is not None:
                    total_d += item_d
            if total_d > 0:
                result["score_deduction"] = total_d

        conf_raw = json_data.get("confidence") if isinstance(json_data, dict) else None
        if isinstance(conf_raw, (int, float)) and 0 <= float(conf_raw) <= 1:
            result["confidence"] = float(conf_raw)

        return result
    
    def _extract_grading_info_from_text(self, text: str) -> Dict:
        """
        从文本中提取评分信息（当LLM没有返回JSON格式时）
        尝试从文本中提取扣分、原因、建议等信息
        """
        import re
        
        result = {
            "score_deduction": 0,
            "reason": "",
            "suggestion": "",
            "confidence": 0.3,  # 从文本提取的信息置信度较低
            "examples": [],
            "details": [],
        }
        
        # 清理文本：处理转义字符和特殊字符
        # 移除转义的引号和换行符
        cleaned_text = text.replace('\\n', '\n').replace('\\"', '"').replace("\\'", "'")
        # 移除多余的空白字符
        cleaned_text = re.sub(r'\s+', ' ', cleaned_text)
        
        # 提取扣分信息（支持多种格式）
        # 匹配模式：扣X分、扣 X 分、共扣X分、总计扣X分等
        # 注意：要匹配中文和英文的"分"字，以及可能的中文引号
        deduction_patterns = [
            r'共扣[：:，,。.\s]*(\d+(?:\.\d+)?)分',  # 共扣6分、共扣：6分等
            r'总计扣[：:，,。.\s]*(\d+(?:\.\d+)?)分',
            r'合计扣[：:，,。.\s]*(\d+(?:\.\d+)?)分',
            r'扣[：:，,。.\s]*(\d+(?:\.\d+)?)分',  # 扣3分、扣：3分等
            r'扣除[：:，,。.\s]*(\d+(?:\.\d+)?)分',
            r'减[：:，,。.\s]*(\d+(?:\.\d+)?)分',
        ]
        
        for pattern in deduction_patterns:
            match = re.search(pattern, cleaned_text)
            if match:
                try:
                    deduction = float(match.group(1))
                    result["score_deduction"] = deduction
                    logger.debug(f"匹配到扣分模式 '{pattern}': {deduction}分")
                    break
                except (ValueError, IndexError):
                    continue
        
        # 如果没有找到明确的扣分，尝试提取多个扣分并求和
        if result["score_deduction"] == 0:
            # 查找所有"扣X分"的模式
            all_deductions = re.findall(r'扣[：:，,。.\s]*(\d+(?:\.\d+)?)分', cleaned_text)
            if all_deductions:
                try:
                    total_deduction = sum(float(d) for d in all_deductions)
                    result["score_deduction"] = total_deduction
                    logger.debug(f"从多个扣分中求和: {all_deductions} -> {total_deduction}分")
                except ValueError:
                    pass
        
        # 如果还是没有找到，尝试更宽松的匹配（包括中文引号等）
        if result["score_deduction"] == 0:
            # 匹配"共扣X分"（即使有中文引号包围）
            loose_patterns = [
                r'["""]?共扣["""]?[：:，,。.\s]*(\d+(?:\.\d+)?)分',
                r'共扣[：:，,。.\s]*(\d+(?:\.\d+)?)分[。，,；;]',  # 共扣6分。、共扣6分，等
            ]
            for loose_pattern in loose_patterns:
                match = re.search(loose_pattern, cleaned_text)
                if match:
                    try:
                        deduction = float(match.group(1))
                        result["score_deduction"] = deduction
                        logger.debug(f"使用宽松模式匹配到扣分: {deduction}分")
                        break
                    except (ValueError, IndexError):
                        continue
        
        # 提取原因和建议
        # 尝试找到"原因"、"问题"、"不足"等关键词后的内容
        reason_patterns = [
            r'原因[：:]\s*(.+?)(?:\n|$)',
            r'问题[：:]\s*(.+?)(?:\n|$)',
            r'不足[：:]\s*(.+?)(?:\n|$)',
        ]
        
        for pattern in reason_patterns:
            match = re.search(pattern, text, re.MULTILINE)
            if match:
                result["reason"] = match.group(1).strip()
                break
        
        # 如果没有找到明确的原因，使用文本的前200字符作为原因
        if not result["reason"]:
            # 去除常见的开头短语
            cleaned_text = re.sub(r'^(检查|该部分|该章节|该内容)[：:]\s*', '', text, flags=re.MULTILINE)
            result["reason"] = cleaned_text[:200].strip()
        
        # 提取建议
        suggestion_patterns = [
            r'建议[：:]\s*(.+?)(?:\n|$)',
            r'改进[：:]\s*(.+?)(?:\n|$)',
            r'应该[：:]\s*(.+?)(?:\n|$)',
        ]
        
        for pattern in suggestion_patterns:
            match = re.search(pattern, text, re.MULTILINE)
            if match:
                result["suggestion"] = match.group(1).strip()
                break
        
        # 如果没有找到明确的建议，尝试从文本中提取改进相关的句子
        if not result["suggestion"]:
            # 查找包含"应该"、"建议"、"需要"等词的句子
            suggestion_sentences = re.findall(r'[^。！？]*[应该建议需要可以][^。！？]*[。！？]', text)
            if suggestion_sentences:
                result["suggestion"] = ' '.join(suggestion_sentences[:3])  # 取前3句
        
        # 提取示例（如果文本中提到）
        example_patterns = [
            r'例如[：:]\s*(.+?)(?:\n|$)',
            r'比如[：:]\s*(.+?)(?:\n|$)',
            r'举例[：:]\s*(.+?)(?:\n|$)',
        ]
        
        examples = []
        for pattern in example_patterns:
            matches = re.findall(pattern, text, re.MULTILINE)
            examples.extend(matches)
        
        if examples:
            result["examples"] = [ex.strip() for ex in examples[:5]]  # 最多5个示例
        
        # 如果仍然没有提取到扣分信息，但文本中有明确的评分描述，尝试降低置信度
        if result["score_deduction"] == 0 and ("扣" in text or "分" in text):
            result["confidence"] = 0.2  # 很低的置信度，表示可能有问题
        
        return result
    
    async def batch_grade_sections(
        self,
        sections: Dict[str, str],
        prompt_templates: Dict[str, str],
        **kwargs
    ) -> Dict[str, Dict]:
        """Grade multiple sections sequentially with fixed delay to avoid rate limit."""
        results = {}
        interval = self.request_interval_seconds if self.request_interval_seconds is not None else getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 2.0)
        min_interval = max(0.0, float(interval))
        section_max_scores = kwargs.get("section_max_scores", {})
        extra_kwargs = dict(kwargs)
        extra_kwargs.pop("section_max_scores", None)
        extra_kwargs.pop("max_score", None)

        for section_key, section_content in sections.items():
            if section_key in prompt_templates:
                try:
                    console_logger.info("[LLM] 开始批改章节: %s", section_key)
                    section_max_score = section_max_scores.get(section_key, kwargs.get("max_score", 10.0))
                    result = await self.grade_section(
                        prompt_templates[section_key],
                        section_content,
                        section_type=section_key,
                        max_score=section_max_score,
                        **extra_kwargs
                    )
                    results[section_key] = result
                    console_logger.info(
                        "[LLM] 章节批改完成: %s, 扣分: %s, 置信度: %s",
                        section_key, result.get('score_deduction', 0), result.get('confidence', 0)
                    )
                except Exception as e:
                    logger.error(f"章节评分失败: {section_key}, 错误: {str(e)}", exc_info=True)
                    results[section_key] = {
                        "score_deduction": None,
                        "reason": f"批改失败: {str(e)}",
                        "suggestion": "请手动检查此部分",
                        "confidence": 0.0,
                        "examples": [],
                        "grading_failed": True,
                    }
                if min_interval > 0:
                    await asyncio.sleep(min_interval)
        return results

    async def grade_section_initial(
        self,
        prompt_template: str,
        section_content: str,
        **kwargs
    ) -> Dict:
        """仅模型1初评，不含 judge/refine。结果含 _built_user_prompt 供后续 judge/refine。"""
        section_type = kwargs.get("section_type", "未知章节")
        max_score = float(kwargs.get("max_score", 10.0) or 10.0)
        prompt = self._compose_grading_user_prompt(prompt_template, section_content, **kwargs)
        # 仅使用 user prompt（prompt_template 自包含）
        messages = [
            {"role": "user", "content": prompt},
        ]
        logger.info("章节初评：section=%s phase=model1", section_type)
        response_text = await self._call_api(messages, temperature=0.3)
        if not response_text:
            raise Exception("Empty response from LLM")

        parsed_json = self._parse_grading_response(response_text)
        if parsed_json is not None:
            result = self._extract_grading_info_from_json(parsed_json, response_text)
        else:
            result = self._extract_grading_info_from_text(response_text)

        base_valid = bool(result) and self._is_valid_grading_output(result, max_score)
        result = self._finalize_grading_result(result, response_text, 1)
        result["grading_failed"] = not base_valid
        result["_built_user_prompt"] = prompt
        return result

    async def judge_section(
        self,
        built_user_prompt: str,
        section_content: str,
        grading_output_text: str,
        max_score: float,
    ) -> Dict:
        """模型2 judge，逻辑与 grade_section 内 judge 段一致。"""
        system_prompt_judge = self._get_judge_system_prompt()
        judge_user_prompt = self._build_judge_prompt(
            original_user_prompt=built_user_prompt,
            section_content=section_content,
            grading_output_text=grading_output_text,
            max_score=max_score,
        )
        messages_judge = [
            {"role": "system", "content": system_prompt_judge},
            {"role": "user", "content": judge_user_prompt},
        ]
        try:
            judge_text = await self._call_api(messages_judge, temperature=0.2)
            parsed_judge = self._parse_grading_response(judge_text or "") if judge_text else None
        except Exception as e:
            logger.warning("judge 调用失败: %s", e, exc_info=True)
            return {
                "need_refine": False,
                "severity": "low",
                "missing_items": [],
                "uncertain_items": [],
                "suggestion_for_review": None,
                "refine_trigger": None,
            }

        if not isinstance(parsed_judge, dict):
            return {
                "need_refine": False,
                "severity": "low",
                "missing_items": [],
                "uncertain_items": [],
                "suggestion_for_review": None,
                "refine_trigger": None,
            }

        judge_needed = bool(parsed_judge.get("need_refine", False))
        judge_severity = parsed_judge.get("severity", "medium") or "medium"
        judge_missing_items = parsed_judge.get("missing_items") or []
        judge_uncertain_items = parsed_judge.get("uncertain_items") or []
        judge_suggestion_for_review = parsed_judge.get("suggestion_for_review", None)

        refine_trigger = {
            "source": "judge",
            "need_refine": judge_needed,
            "severity": judge_severity,
            "missing_items": judge_missing_items,
            "uncertain_items": judge_uncertain_items,
            "suggestion_for_review": judge_suggestion_for_review,
        }

        if judge_needed and not (judge_missing_items or judge_uncertain_items):
            judge_needed = False
            judge_severity = "low"

        return {
            "need_refine": judge_needed,
            "severity": judge_severity,
            "missing_items": judge_missing_items,
            "uncertain_items": judge_uncertain_items,
            "suggestion_for_review": judge_suggestion_for_review,
            "refine_trigger": refine_trigger,
        }

    async def refine_section(
        self,
        built_user_prompt: str,
        section_content: str,
        last_output_text: str,
        refine_info: Dict,
        max_score: float,
        refine_attempt_idx: int = 2,
        **kwargs
    ) -> Dict:
        """模型1 定向重评（与 grade_section 内 refine 一致）。"""
        section_type = kwargs.get("section_type", "未知章节")
        refine_hints = {
            "missing_items": refine_info.get("missing_items") or [],
            "uncertain_items": refine_info.get("uncertain_items") or [],
            "suggestion_for_review": refine_info.get("suggestion_for_review"),
        }
        user_content = self._build_refine_prompt(
            built_user_prompt,
            section_content,
            last_output_text,
            target_hints=refine_hints,
        )
        # 仅使用 user prompt（prompt_template 自包含）
        messages = [
            {"role": "user", "content": user_content},
        ]
        logger.info("章节重评：section=%s phase=model1_refine attempt=%s", section_type, refine_attempt_idx)
        response_text = await self._call_api(messages, temperature=0.3)
        if not response_text:
            return self._finalize_grading_result(
                {
                    "score_deduction": 0,
                    "reason": "重评失败：模型无响应",
                    "suggestion": "",
                    "confidence": 0.0,
                    "examples": [],
                    "grading_failed": True,
                },
                "",
                refine_attempt_idx,
            )

        parsed_json = self._parse_grading_response(response_text)
        if parsed_json is not None:
            result = self._extract_grading_info_from_json(parsed_json, response_text)
        else:
            result = self._extract_grading_info_from_text(response_text)

        base_valid = bool(result) and self._is_valid_grading_output(result, max_score)
        result = self._finalize_grading_result(result, response_text, refine_attempt_idx)
        result["grading_failed"] = not base_valid
        return result

    async def batch_grade_sections_initial(
        self,
        sections: Dict[str, str],
        prompt_templates: Dict[str, str],
        **kwargs
    ) -> Dict[str, Dict]:
        """并发初评全部章节（仅模型1）。"""
        section_max_scores = kwargs.get("section_max_scores", {})
        extra = dict(kwargs)
        extra.pop("section_max_scores", None)
        extra.pop("max_score", None)

        max_conc = max(1, int(getattr(settings, "LLM_MAX_CONCURRENT_REQUESTS", 5) or 1))
        semaphore = asyncio.Semaphore(max_conc)

        async def grade_one(section_key: str, section_content: str):
            async with semaphore:
                try:
                    sm = section_max_scores.get(section_key, kwargs.get("max_score", 10.0))
                    r = await self.grade_section_initial(
                        prompt_templates[section_key],
                        section_content,
                        section_type=section_key,
                        max_score=sm,
                        **extra,
                    )
                    return section_key, r
                except Exception as e:
                    logger.error("初评失败 %s: %s", section_key, e, exc_info=True)
                    sm = section_max_scores.get(section_key, kwargs.get("max_score", 10.0))
                    try:
                        built = self._compose_grading_user_prompt(
                            prompt_templates[section_key],
                            section_content,
                            section_type=section_key,
                            max_score=sm,
                            **extra,
                        )
                    except Exception:
                        built = ""
                    return section_key, {
                        "score_deduction": 0,
                        "reason": f"初评失败: {e}",
                        "suggestion": "",
                        "confidence": 0.0,
                        "examples": [],
                        "grading_failed": True,
                        "raw_response": "",
                        "refine_attempts": 1,
                        "_built_user_prompt": built,
                    }

        tasks = [grade_one(k, v) for k, v in sections.items() if k in prompt_templates]
        if not tasks:
            return {}
        pairs = await asyncio.gather(*tasks)
        return {k: r for k, r in pairs}

    async def batch_grade_sections_phased(
        self,
        sections: Dict[str, str],
        prompt_templates: Dict[str, str],
        **kwargs
    ) -> Dict[str, Dict]:
        """批量初评 -> 逐章 judge -> 仅对需重评章节 refine。返回结构与 batch_grade_sections 一致。"""
        section_max_scores = kwargs.get("section_max_scores", {})
        extra = dict(kwargs)
        extra.pop("section_max_scores", None)
        extra.pop("max_score", None)

        initial = await self.batch_grade_sections_initial(
            sections, prompt_templates, section_max_scores=section_max_scores, **extra
        )
        max_refine = max(0, int(getattr(settings, "GRADE_SECTION_BATCH_MAX_REFINE_ATTEMPTS", 2) or 0))
        interval = (
            self.request_interval_seconds
            if self.request_interval_seconds is not None
            else getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 2.0)
        )
        min_interval = max(0.0, float(interval))

        final_out: Dict[str, Dict] = {}

        for section_key, section_content in sections.items():
            if section_key not in prompt_templates:
                continue

            init = initial.get(section_key) or {}
            built_prompt = init.get("_built_user_prompt")
            max_score = float(section_max_scores.get(section_key, kwargs.get("max_score", 10.0)) or 10.0)
            st_kwargs = dict(extra, section_type=section_key, max_score=max_score)

            if not built_prompt:
                built_prompt = self._compose_grading_user_prompt(
                    prompt_templates[section_key], section_content, **st_kwargs
                )

            raw1 = init.get("raw_response", "") or ""

            if init.get("grading_failed"):
                judge_info = {
                    "need_refine": True,
                    "severity": "high",
                    "missing_items": ["JSON/字段不完整或质量不达标"],
                    "uncertain_items": [],
                    "suggestion_for_review": "请补全 JSON 字段，并让 reason/suggestion 更具体。",
                    "refine_trigger": None,
                }
            else:
                try:
                    judge_info = await self.judge_section(
                        built_prompt,
                        section_content,
                        raw1,
                        max_score,
                    )
                except Exception as e:
                    logger.warning("judge 失败 %s: %s", section_key, e, exc_info=True)
                    judge_info = {
                        "need_refine": False,
                        "severity": "low",
                        "missing_items": [],
                        "uncertain_items": [],
                        "suggestion_for_review": None,
                        "refine_trigger": None,
                    }

            if min_interval > 0:
                await asyncio.sleep(min_interval)

            cur = {k: v for k, v in init.items() if k != "_built_user_prompt"}

            need_refine = bool(judge_info.get("need_refine"))
            judge_severity = judge_info.get("severity") or "low"

            rt = judge_info.get("refine_trigger")
            if rt is not None:
                cur["refine_trigger"] = rt

            if not need_refine:
                final_out[section_key] = cur
                continue

            if judge_severity == "low":
                cur["confidence"] = min(float(cur.get("confidence", 0.5) or 0.5), 0.7)
                if judge_info.get("suggestion_for_review"):
                    cur["reason"] = (cur.get("reason", "") or "") + f"；judge 建议：{judge_info['suggestion_for_review']}"
                cur["refine_improved"] = False
                final_out[section_key] = cur
                continue

            if max_refine == 0:
                cur["grading_failed"] = True
                cur["confidence"] = min(float(cur.get("confidence", 0.5) or 0.5), 0.4)
                if judge_info.get("suggestion_for_review"):
                    cur["reason"] = (cur.get("reason", "") or "") + f"；judge 指出仍需复核：{judge_info['suggestion_for_review']}"
                cur["refine_improved"] = False
                final_out[section_key] = cur
                continue

            last_raw = cur.get("raw_response", "")
            refined_ok = False
            for attempt in range(max_refine):
                refine_idx = 2 + attempt
                refined = await self.refine_section(
                    built_prompt,
                    section_content,
                    last_raw,
                    judge_info,
                    max_score,
                    refine_attempt_idx=refine_idx,
                    **st_kwargs,
                )
                if not refined.get("grading_failed"):
                    cur = refined
                    if rt is not None:
                        cur["refine_trigger"] = rt
                    cur["refine_improved"] = True
                    refined_ok = True
                    break
                last_raw = refined.get("raw_response", last_raw)

            if not refined_ok:
                cur["grading_failed"] = True
                cur["confidence"] = min(float(cur.get("confidence", 0.5) or 0.5), 0.3)
                cur["reason"] = (cur.get("reason", "") or "") + "；多次重评仍不合格，请人工复核"
                cur["refine_improved"] = False

            if min_interval > 0:
                await asyncio.sleep(min_interval)

            final_out[section_key] = cur

        return final_out


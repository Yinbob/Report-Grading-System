"""
LLM API client for integrating with various LLM providers
"""
import json
import httpx
from typing import Dict, Optional, List
from app.config import settings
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

    async def grade_section(
        self,
        prompt_template: str,
        section_content: str,
        **kwargs
    ) -> Dict:
        """Grade a section of the document"""
        section_type = kwargs.get('section_type', '未知章节')
        
        logger.debug(f"准备批改章节: {section_type}, 内容长度: {len(section_content)} 字符")
        
        # Build prompt
        prompt = self._build_prompt(
            prompt_template,
            section_content=section_content,
            **kwargs
        )
        
        # 检查prompt模板中是否包含章节内容占位符
        has_section_content_placeholder = (
            '{{section_content}}' in prompt_template or 
            '{section_content}' in prompt_template
        )
        
        # 如果prompt模板中没有章节内容占位符，自动添加章节内容
        if not has_section_content_placeholder and section_content:
            logger.debug(f"Prompt模板中未找到章节内容占位符，自动将章节内容添加到prompt末尾")
            prompt = f"{prompt}\n\n请批改以下章节内容：\n\n{section_content}"
        
        logger.debug(f"构建Prompt模板 - 章节: {section_type}, 模板长度: {len(prompt_template)} 字符, 最终Prompt长度: {len(prompt)} 字符")
        
        # Add system message with explicit JSON format requirement
        system_message = {
            "role": "system",
            "content": """你是一位严格的大学计算机专业教授，正在批改学术综述报告。

请严格按照以下JSON格式输出评分结果，不要添加任何其他文字说明：

{
  "score_deduction": 扣分数字（浮点数，例如：2.5 或 0），
  "reason": "扣分原因（字符串，详细说明为什么扣分）",
  "suggestion": "改进建议（字符串，提供具体的改进建议）",
  "confidence": 置信度（浮点数，0-1之间，表示评分结果的可靠程度）
}

重要要求：
1. 必须输出有效的JSON格式，不要包含markdown代码块标记（```json等）
2. score_deduction是扣分数量，不是得分（例如：如果满分10分，实际得8分，则score_deduction为2）
3. reason必须详细说明扣分原因，不能为空
4. suggestion提供具体的改进建议
5. confidence表示你对这个评分结果的信心程度（0-1之间）

请直接输出JSON，不要添加任何前缀或后缀文字。"""
        }
        
        user_message = {
            "role": "user",
            "content": prompt
        }
        
        # Call API
        logger.debug(f"调用大模型API评分章节: {section_type}")
        
        response_text = await self._call_api([system_message, user_message], temperature=0.3)
        
        if not response_text:
            raise Exception("Empty response from LLM")
        
        logger.debug(f"大模型响应 - 章节: {section_type}, 响应长度: {len(response_text)} 字符")
        
        # Try to extract JSON from response
        parsed_json = None
        
        # Strategy 1: Try to find and parse JSON directly
        try:
            json_start = response_text.find('{')
            json_end = response_text.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = response_text[json_start:json_end]
                parsed_json = json.loads(json_str)
        except json.JSONDecodeError:
            pass
        
        # Strategy 2: If JSON parsing failed, try to extract JSON from code blocks
        if parsed_json is None:
            try:
                import re
                # Look for JSON in code blocks (```json ... ``` or ``` ... ```)
                json_block_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
                match = re.search(json_block_pattern, response_text, re.DOTALL)
                if match:
                    json_str = match.group(1)
                    parsed_json = json.loads(json_str)
            except (json.JSONDecodeError, AttributeError):
                pass
        
        # If JSON was parsed successfully, extract grading info from JSON
        if parsed_json is not None:
            result = self._extract_grading_info_from_json(parsed_json, response_text)
        else:
            # Strategy 3: If still no JSON, try to extract information from text
            result = self._extract_grading_info_from_text(response_text)
        
        # Ensure result has all required fields
        required_fields = {
            "score_deduction": 0,
            "reason": "",
            "suggestion": "",
            "confidence": 0.5,
            "examples": []
        }
        for key, default_value in required_fields.items():
            if key not in result:
                result[key] = default_value
        
        # Add raw_response to result for debugging
        result["raw_response"] = response_text
        
        console_logger.info(
            "[LLM] 章节批改完成: %s, 扣分: %s, 置信度: %s",
            section_type, result.get('score_deduction', 0), result.get('confidence', 0.5)
        )
        logger.debug(
            f"章节评分完成 - 章节: {section_type}, "
            f"扣分: {result.get('score_deduction', 0)}, "
            f"置信度: {result.get('confidence', 0.5)}"
        )
        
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
            "confidence": 0.8,  # JSON格式的置信度较高
            "examples": []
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
            "examples": []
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
        import asyncio
        results = {}
        interval = self.request_interval_seconds if self.request_interval_seconds is not None else getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 2.0)
        min_interval = max(0.0, float(interval))

        for section_key, section_content in sections.items():
            if section_key in prompt_templates:
                try:
                    console_logger.info("[LLM] 开始批改章节: %s", section_key)
                    result = await self.grade_section(
                        prompt_templates[section_key],
                        section_content,
                        section_type=section_key,
                        **kwargs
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


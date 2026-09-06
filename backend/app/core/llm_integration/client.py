"""
LLM API client for integrating with various LLM providers
"""
import asyncio
import json
import re
import threading
import weakref
from datetime import date
import statistics
import httpx
from typing import Any, Dict, List, Optional, Tuple
from app.config import settings
from app.core.llm_integration.prompt_loader import get_prompt
from app.utils.logger import get_logger
from app.utils.text_tools import (
    COUNT_CHARACTERS_TOOL,
    COUNT_REFERENCE_ENTRIES_TOOL,
    count_characters,
    count_reference_entries,
)

logger = get_logger("llm_client")
console_logger = get_logger()

_MAX_LOG_CONTENT_LEN = 8000

# httpx.AsyncClient / asyncio.Semaphore 均绑定创建时所在的事件循环。
# 纯大模型查重等路径在 ThreadPoolExecutor 内对每次调用 asyncio.run()，循环结束即关闭；
# 若全局只持有一个 AsyncClient，下一轮流会复用「已死循环上的客户端」→ RuntimeError: Event loop is closed。
_httpx_clients_lock = threading.Lock()
_httpx_by_loop_id: Dict[int, Tuple[weakref.ref, httpx.AsyncClient]] = {}

_sem_lock = threading.Lock()
_sem_by_loop_id: Dict[int, Tuple[weakref.ref, asyncio.Semaphore]] = {}


async def _get_shared_httpx_client() -> httpx.AsyncClient:
    loop = asyncio.get_running_loop()
    lid = id(loop)
    to_close: List[httpx.AsyncClient] = []

    with _httpx_clients_lock:
        for stored_lid, (wref, cli) in list(_httpx_by_loop_id.items()):
            lr = wref()
            if lr is None or lr.is_closed():
                _httpx_by_loop_id.pop(stored_lid, None)
                to_close.append(cli)

        ent = _httpx_by_loop_id.get(lid)
        if ent is not None:
            wref, cli = ent
            lr = wref()
            if lr is loop and not loop.is_closed():
                return cli
            _httpx_by_loop_id.pop(lid, None)
            to_close.append(cli)

    for cli in to_close:
        try:
            await cli.aclose()
        except Exception:
            pass

    with _httpx_clients_lock:
        ent = _httpx_by_loop_id.get(lid)
        if ent is not None:
            return ent[1]
        cli = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            timeout=httpx.Timeout(600.0),
        )
        _httpx_by_loop_id[lid] = (weakref.ref(loop), cli)
        return cli


async def close_shared_httpx_client() -> None:
    global _httpx_by_loop_id
    to_close: List[httpx.AsyncClient] = []
    with _httpx_clients_lock:
        for _lid, (_wref, cli) in list(_httpx_by_loop_id.items()):
            to_close.append(cli)
        _httpx_by_loop_id.clear()
    for cli in to_close:
        try:
            await cli.aclose()
        except Exception:
            pass


async def _get_global_llm_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    lid = id(loop)
    mx = int(getattr(settings, "LLM_MAX_CONCURRENT_REQUESTS", 8) or 8)
    mx = max(1, min(mx, 128))

    with _sem_lock:
        for stored_lid, (wref, sem) in list(_sem_by_loop_id.items()):
            lr = wref()
            if lr is None or lr.is_closed():
                _sem_by_loop_id.pop(stored_lid, None)

        ent = _sem_by_loop_id.get(lid)
        if ent is not None:
            wref, sem = ent
            lr = wref()
            if lr is loop and not loop.is_closed():
                return sem
            _sem_by_loop_id.pop(lid, None)

        sem = asyncio.Semaphore(mx)
        _sem_by_loop_id[lid] = (weakref.ref(loop), sem)
        return sem

# 首次输出未通过 JSON 校验时，追加到用户提示末尾（仅重试一次）
_GRADE_JSON_RETRY_HINT_SUFFIX = (
    "\n\n【系统提示】上一次回复未能通过 JSON 校验。"
    "请**仅输出一个 UTF-8 JSON 对象**，不要使用 Markdown 代码块，不要在 JSON 外写任何说明；"
    "必须包含：score_deduction（数字）、reason、suggestion、examples（数组）；details 可选；"
    "details 内每项须为合法 JSON；字符串内换行请用 \\n。"
)

GRADING_SECTION_TOOLS: List[Dict[str, Any]] = [
    COUNT_CHARACTERS_TOOL,
    COUNT_REFERENCE_ENTRIES_TOOL,
]


def _execute_grading_tool(name: str, arguments_json: str, section_content: str) -> str:
    try:
        args = json.loads(arguments_json or "{}")
    except json.JSONDecodeError:
        args = {}
    raw = args.get("text", "")
    text = raw if isinstance(raw, str) else (str(raw) if raw is not None else "")
    if not text.strip():
        text = section_content or ""
    if name == "count_characters":
        return json.dumps({"character_count": count_characters(text)}, ensure_ascii=False)
    if name == "count_reference_entries":
        return json.dumps(
            {"reference_entry_count": count_reference_entries(text)},
            ensure_ascii=False,
        )
    return json.dumps({"error": f"未知工具: {name}"}, ensure_ascii=False)


def _grading_assistant_api_dict(raw: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"role": "assistant", "content": raw.get("content")}
    if raw.get("tool_calls"):
        out["tool_calls"] = raw["tool_calls"]
    return out


def _strip_markdown_json_fence_text(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    m = re.match(r"^```(?:json)?\s*\r?\n?", t, re.IGNORECASE)
    if m:
        t = t[m.end() :]
    t = t.rstrip()
    if t.endswith("```"):
        t = t[:-3].rstrip()
    return t


def _fallback_grading_dict_from_malformed_output(text: str) -> Optional[Dict[str, Any]]:
    """
    当模型在 JSON 内嵌套了非法结构（如 details 里写出伪 JSON）导致整体无法 parse 时，
    仍尝试从文本中提取 score_deduction 及可选的 reason，避免扣分被误判为 0。
    """
    if not text or '"score_deduction"' not in text:
        return None
    m_sd = re.search(r'"score_deduction"\s*:\s*([\d.]+)', text)
    if not m_sd:
        return None
    try:
        sd = float(m_sd.group(1))
    except ValueError:
        return None
    out: Dict[str, Any] = {
        "score_deduction": sd,
        "reason": "",
        "suggestion": "",
        "examples": [],
        "details": [],
        "grading_json_recovered": True,
    }
    m_rs = re.search(r'"reason"\s*:\s*"((?:[^"\\]|\\.)*)"', text, re.DOTALL)
    if m_rs:
        raw = m_rs.group(1)
        out["reason"] = (
            raw.replace("\\n", "\n")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
    m_sg = re.search(r'"suggestion"\s*:\s*"((?:[^"\\]|\\.)*)"', text, re.DOTALL)
    if m_sg:
        raw = m_sg.group(1)
        out["suggestion"] = (
            raw.replace("\\n", "\n")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
    return out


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
                 request_interval_seconds: Optional[float] = None,
                 connect_timeout: Optional[int] = None,
                 read_timeout: Optional[int] = None):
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
        self.connect_timeout = float(
            connect_timeout if connect_timeout is not None else settings.LLM_CONNECT_TIMEOUT
        )
        base_read = float(read_timeout if read_timeout is not None else settings.LLM_READ_TIMEOUT)
        self.read_timeout = max(base_read, float(self.timeout))

    def _httpx_timeout(self) -> httpx.Timeout:
        return httpx.Timeout(self.read_timeout, connect=self.connect_timeout)
    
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

    def _parse_grading_response(self, response_text: str) -> Optional[Dict]:
        from json import JSONDecoder

        text = _strip_markdown_json_fence_text(response_text or "")
        if not text:
            return None

        decoder = JSONDecoder()
        for i, ch in enumerate(text):
            if ch != "{":
                continue
            try:
                obj, _ = decoder.raw_decode(text, i)
                if isinstance(obj, dict) and "score_deduction" in obj:
                    return obj
            except json.JSONDecodeError:
                continue

        try:
            match = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", text, re.IGNORECASE)
            if match:
                return json.loads(match.group(1))
        except (json.JSONDecodeError, AttributeError):
            pass

        try:
            json_start = text.find("{")
            json_end = text.rfind("}") + 1
            if json_start >= 0 and json_end > json_start:
                return json.loads(text[json_start:json_end])
        except json.JSONDecodeError:
            pass

        return _fallback_grading_dict_from_malformed_output(text)
    
    def _ensure_api_key(self) -> None:
        if not self.api_key:
            raise Exception(
                "LLM API Key 未配置。请在 backend/.env 文件中设置 LLM_API_KEY，"
                "或设置环境变量 LLM_API_KEY。"
                "例如：LLM_API_KEY=sk-your-api-key-here"
            )

    def _build_chat_completions_url_and_auth(self) -> tuple:
        """解析 chat/completions 的 URL 与 Authorization 头（与 OpenAI 兼容服务商共用）。"""
        import re

        self._ensure_api_key()
        api_base_lower = self.api_base.lower()
        is_full_url = "/chat/completions" in self.api_base

        no_bearer_providers = [
            "bigmodel.cn", "zhipu",
            "qianwen", "dashscope", "aliyun",
        ]
        use_bearer = True
        for provider in no_bearer_providers:
            if provider in api_base_lower:
                use_bearer = False
                break

        if use_bearer:
            auth_header = f"Bearer {self.api_key}"
        else:
            auth_header = self.api_key

        headers = {
            "Content-Type": "application/json",
            "Authorization": auth_header,
        }

        if is_full_url:
            url = self.api_base
        else:
            api_base_clean = self.api_base.rstrip("/")
            version_match = re.search(r"/v(\d+)", api_base_clean)
            if version_match:
                url = f"{api_base_clean}/chat/completions"
            elif "bigmodel.cn" in api_base_lower or "zhipu" in api_base_lower:
                url = f"{api_base_clean}/v4/chat/completions"
            elif "dashscope" in api_base_lower or "qianwen" in api_base_lower:
                url = f"{api_base_clean}/v1/chat/completions"
            else:
                url = f"{api_base_clean}/v1/chat/completions"

        return url, headers

    async def _chat_completion_with_retries(
        self,
        messages: List[Dict],
        temperature: float = 0.7,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        调用 chat/completions，返回 choices[0].message（可含 tool_calls，content 可为 null）。
        """
        url, headers = self._build_chat_completions_url_and_auth()
        data: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": self.max_tokens,
        }
        if tools is not None:
            data["tools"] = tools
        if tool_choice is not None:
            data["tool_choice"] = tool_choice

        tools_info = len(tools) if tools else 0
        console_logger.info(
            "[LLM] 请求 -> model=%s url=%s messages=%d temperature=%.2f max_tokens=%s tools=%s",
            self.model, url, len(messages), temperature, self.max_tokens, tools_info,
        )
        if settings.LLM_LOG_FULL_PROMPTS:
            console_logger.info("[LLM] 模型输入:\n%s", _format_messages_for_log(messages))
        else:
            nchars = 0
            for m in messages:
                c = m.get("content", "")
                nchars += len(c) if isinstance(c, str) else len(str(c))
            console_logger.info(
                "[LLM] 模型输入(摘要): messages=%d 约 %d 字符（完整内容已省略，可设置 LLM_LOG_FULL_PROMPTS=true）",
                len(messages),
                nchars,
            )

        for attempt in range(self.max_retries):
            sem = await _get_global_llm_semaphore()
            async with sem:
                try:
                    client = await _get_shared_httpx_client()
                    response = await client.post(
                        url, headers=headers, json=data, timeout=self._httpx_timeout()
                    )
                    response.raise_for_status()
                    result = response.json()
                    if not isinstance(result, dict) or "choices" not in result or not result["choices"]:
                        logger.warning("[LLM] 响应格式异常: choices 为空或缺失")
                        return None
                    msg = result["choices"][0].get("message")
                    if not isinstance(msg, dict):
                        logger.warning("[LLM] 响应格式异常: message 非 dict")
                        return None
                    tool_calls = msg.get("tool_calls")
                    content = msg.get("content")
                    if tool_calls:
                        console_logger.info(
                            "[LLM] 模型输出: tool_calls=%s",
                            len(tool_calls) if isinstance(tool_calls, list) else tool_calls,
                        )
                    elif content is not None:
                        out = (content or "").strip()
                        out_preview = out if len(out) <= _MAX_LOG_CONTENT_LEN else (
                            out[:_MAX_LOG_CONTENT_LEN] + f"\n...(已截断，共 {len(out)} 字符)"
                        )
                        console_logger.info("[LLM] 模型输出 (长度=%d 字符):\n%s", len(out), out_preview)
                    else:
                        console_logger.info("[LLM] 模型输出: content 与 tool_calls 均为空")
                    return msg
                except httpx.HTTPStatusError as e:
                    error_detail = f"HTTP {e.response.status_code}"
                    try:
                        error_body = e.response.json()
                        if "message" in error_body:
                            error_detail += f": {error_body['message']}"
                        elif "error" in error_body:
                            if isinstance(error_body["error"], dict):
                                error_detail += f": {error_body['error'].get('message', str(error_body['error']))}"
                            else:
                                error_detail += f": {error_body['error']}"
                    except Exception:
                        error_detail += f": {e.response.text[:200]}"

                    status = int(e.response.status_code)
                    if status in (400, 401, 403, 404):
                        raise Exception(f"LLM API 请求失败: {error_detail}")
                    if status == 429:
                        retry_after = e.response.headers.get("Retry-After")
                        if retry_after:
                            try:
                                wait_time = int(retry_after)
                            except ValueError:
                                wait_time = 15 * (attempt + 1)
                        else:
                            wait_time = 15 * (attempt + 1)
                        wait_time = float(wait_time) + (0.1 * (attempt + 1))
                        logger.warning(
                            f"[LLM] 失败 (尝试 {attempt + 1}/{self.max_retries}): {error_detail}，等待 {wait_time} 秒后重试",
                            extra={"attempt": attempt + 1, "max_retries": self.max_retries, "url": url},
                        )
                        await asyncio.sleep(wait_time)
                    elif status >= 500 or status in (408, 409):
                        base = min(30.0, float(2 ** attempt))
                        jitter = 0.2 * base
                        wait_time = base + (jitter * (0.5 + (attempt % 10) / 10.0))
                        logger.warning(
                            f"[LLM] 上游错误 (尝试 {attempt + 1}/{self.max_retries}): {error_detail}，{wait_time:.1f} 秒后重试",
                            extra={"attempt": attempt + 1, "max_retries": self.max_retries, "url": url},
                        )
                        await asyncio.sleep(wait_time)
                    else:
                        raise Exception(f"LLM API 请求失败: {error_detail}")

                    if attempt == self.max_retries - 1:
                        raise Exception(f"LLM API call failed after {self.max_retries} attempts: {error_detail}")
                    continue
                except httpx.TimeoutException as e:
                    base = min(30.0, float(2 ** attempt))
                    wait = min(60.0, base + 0.5)
                    logger.warning(
                        "[LLM] 超时 (%s，尝试 %s/%s)，%s 秒后重试；若频繁出现可在 .env 增大 LLM_READ_TIMEOUT（当前读超时 %.0fs）",
                        type(e).__name__,
                        attempt + 1,
                        self.max_retries,
                        wait,
                        self.read_timeout,
                    )
                    if attempt == self.max_retries - 1:
                        raise Exception(
                            f"LLM API 超时（已重试 {self.max_retries} 次）: {e}；可尝试增大 LLM_READ_TIMEOUT 或检查网络/服务商"
                        ) from e
                    await asyncio.sleep(wait)
                    continue
                except Exception as e:
                    base = min(10.0, float(2 ** attempt))
                    wait = min(30.0, base + 0.5)
                    logger.warning(
                        f"[LLM] 异常 (尝试 {attempt + 1}/{self.max_retries}): {str(e)}",
                        extra={"attempt": attempt + 1, "max_retries": self.max_retries},
                        exc_info=True,
                    )
                    if attempt == self.max_retries - 1:
                        raise Exception(f"LLM API call failed after {self.max_retries} attempts: {str(e)}")
                    await asyncio.sleep(wait)
                    continue

        return None

    async def chat_completion_assistant_message(
        self,
        messages: List[Dict],
        temperature: float = 0.7,
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: Optional[Any] = None,
    ) -> Optional[Dict[str, Any]]:
        """供 Function Calling：返回 assistant 的 message 对象（含 content / tool_calls）。"""
        return await self._chat_completion_with_retries(
            messages, temperature, tools=tools, tool_choice=tool_choice
        )

    async def _call_api(self, messages: List[Dict], temperature: float = 0.7) -> Optional[str]:
        """Call LLM API，仅返回纯文本 content（不含工具调用流程）。"""
        msg = await self._chat_completion_with_retries(messages, temperature)
        if not msg:
            return None
        if msg.get("tool_calls"):
            logger.warning("[LLM] 响应含 tool_calls，当前调用路径仅支持纯文本，忽略 tool_calls")
            return None
        content = msg.get("content")
        if content is None:
            return None
        out = (content or "").strip() or None
        return out

    async def call_api(self, messages: List[Dict], temperature: float = 0.7) -> Optional[str]:
        """Public API for calling LLM (used by section_matcher etc.)."""
        return await self._call_api(messages, temperature)

    def _finalize_grading_result(
        self,
        final_result: Optional[Dict],
        raw_resp: Optional[str],
        grading_rounds: int,
        max_score: float,
    ) -> Dict:
        if final_result is None:
            final_result = {
                "score_deduction": 0.0,
                "reason": "无法解析模型输出",
                "suggestion": "",
                "examples": [],
                "details": [],
                "grading_failed": True,
            }
        else:
            try:
                sd = float(final_result.get("score_deduction", 0) or 0)
            except (TypeError, ValueError):
                sd = 0.0
            final_result["score_deduction"] = max(0.0, min(sd, float(max_score)))

        required_fields = {
            "score_deduction": 0.0,
            "reason": "",
            "suggestion": "",
            "examples": [],
            "details": [],
        }
        for k, v in required_fields.items():
            if k not in final_result:
                final_result[k] = v

        final_result["raw_response"] = raw_resp or ""
        final_result["grading_rounds"] = grading_rounds
        return final_result

    def _parse_grading_json_payload(self, data: Any, max_score: float) -> Optional[Dict[str, Any]]:
        """仅接受顶层 JSON 对象中的字段；扣分以模型输出的 score_deduction 为最终值。"""
        if not isinstance(data, dict):
            return None
        if "score_deduction" not in data:
            return None
        try:
            d = float(data.get("score_deduction"))
        except (TypeError, ValueError):
            return None
        d = max(0.0, min(d, float(max_score)))

        details = data.get("details")
        if not isinstance(details, list):
            details = []
        examples = data.get("examples")
        if not isinstance(examples, list):
            examples = []

        def _str_field(key: str) -> str:
            v = data.get(key)
            if v is None:
                return ""
            if isinstance(v, str):
                return v
            return str(v)

        return {
            "score_deduction": d,
            "reason": _str_field("reason"),
            "suggestion": _str_field("suggestion"),
            "examples": examples,
            "details": details,
        }

    def _compose_grading_user_prompt(self, prompt_template: str, section_content: str, **kwargs) -> str:
        total_chars = len(section_content or "")
        report_title = kwargs.get("report_title")
        section_type = kwargs.get("section_type")
        prefix_lines = []
        if isinstance(report_title, str):
            rt = report_title.strip()
            if rt:
                prefix_lines.append(f"【报告题目】{rt}")
        if isinstance(section_type, str):
            st = section_type.strip()
            if st and st != "未知章节":
                prefix_lines.append(f"【当前章节】{st}")
        try:
            _mx = float(kwargs.get("max_score", 10.0) or 10.0)
        except (TypeError, ValueError):
            _mx = 10.0
        prefix_lines.append(f"【本章该条满分】{_mx}")
        prefix_lines.append(f"【批改基准】当前公历年份为 {date.today().year} 年。")

        parts: List[str] = []
        if prefix_lines:
            parts.append("\n".join(prefix_lines))
        parts.append(get_prompt("grade_v1"))

        _bp: Dict[str, Any] = {**kwargs, "section_content": section_content, "total_chars": total_chars}
        _bp["章节内容"] = section_content
        prompt = self._build_prompt(prompt_template, **_bp)
        parts.append(prompt)
        prompt = "\n\n".join(p for p in parts if p)
        # 兜底：若评分规则模板没显式包含章节正文占位符，则把正文追加到末尾。
        # 注意：为避免同一章正文在同一条消息中重复出现，这里还会检测正文是否已被模板“硬编码”进去。
        import re
        has_section_content_placeholder = bool(
            re.search(r"\{\{\s*section_content\s*\}\}|\{\s*section_content\s*\}", prompt_template)
            or re.search(r"\{\{\s*章节内容\s*\}\}|\{\s*章节内容\s*\}", prompt_template)
        )
        section_already_in_prompt = bool(section_content and section_content.strip() and (section_content in prompt))
        if (not has_section_content_placeholder) and section_content and (not section_already_in_prompt):
            logger.debug(
                "评分规则 prompt_template 未含 {section_content} 或 {章节内容}，已将本章正文追加到用户提示末尾"
            )
            prompt = f"{prompt}\n\n请批改以下章节内容：\n\n{section_content}"
        return prompt

    def _grading_temperature(self) -> float:
        return float(getattr(settings, "LLM_GRADING_TEMPERATURE", 0.0))

    def _merge_grade_section_votes(
        self,
        runs: List[Dict],
        max_score: float,
        agg_mode: str = "auto",
        use_first_text: bool = True,
    ) -> Dict:
        if not runs:
            return {}
        mx = float(max_score)
        if len(runs) == 1:
            return dict(runs[0])

        usable: List[Tuple[float, Dict]] = []
        for r in runs:
            if not isinstance(r, dict):
                continue
            if r.get("grading_failed"):
                continue
            try:
                d = float(r.get("score_deduction", 0) or 0)
            except (TypeError, ValueError):
                continue
            usable.append((d, r))

        if not usable:
            out = dict(runs[0])
            out["grading_vote_count"] = len(runs)
            out["grading_vote_usable_count"] = 0
            out["grading_rounds"] = len(runs)
            return out

        deductions = [t[0] for t in usable]
        if agg_mode == "mean":
            agg = float(statistics.mean(deductions))
            agg_mode = "mean"
        elif agg_mode == "median":
            agg = float(statistics.median(deductions))
            agg_mode = "median"
        elif len(deductions) >= 3:
            agg = float(statistics.median(deductions))
            agg_mode = "median"
        else:
            agg = float(statistics.mean(deductions))
            agg_mode = "mean"
        agg = max(0.0, min(agg, mx))

        # 同模型重复调用：文字采用第一次调用的输出（保持连贯稳定）
        if use_first_text:
            best = usable[0][1]
        else:
            best = min(usable, key=lambda t: abs(t[0] - agg))[1]
        out = dict(best)
        out["score_deduction"] = agg
        out["grading_vote_aggregation"] = agg_mode
        out["grading_vote_count"] = len(runs)
        out["grading_vote_usable_count"] = len(usable)
        out["grading_vote_deductions"] = [round(x, 4) for x in deductions]
        out["grading_rounds"] = len(runs)
        return out

    def _merge_multi_model_votes(
        self,
        runs: List[Dict],
        max_score: float,
        all_clients: list,
        model_weights: dict,
    ) -> Dict:
        """多模型投票聚合：加权平均分数，文字取权重最高模型的输出。"""
        if not runs:
            return {}
        mx = float(max_score)

        usable: List[Tuple[float, Dict, Any]] = []
        for i, r in enumerate(runs):
            if not isinstance(r, dict) or r.get("grading_failed"):
                continue
            try:
                d = float(r.get("score_deduction", 0) or 0)
            except (TypeError, ValueError):
                continue
            config_id = all_clients[i][0] if i < len(all_clients) else None
            usable.append((d, r, config_id))

        out = dict(runs[0]) if runs else {}
        out["grading_vote_aggregation"] = "weighted_mean"
        out["grading_vote_count"] = len(runs)
        out["grading_vote_usable_count"] = len(usable)
        out["grading_rounds"] = len(runs)

        if not usable:
            return out

        def _weight_for(config_id: Any) -> float:
            key = str(config_id) if config_id else "primary"
            try:
                w = float(model_weights.get(key, 1.0) or 1.0)
            except (TypeError, ValueError):
                w = 1.0
            return max(0.1, min(3.0, w))

        total_weight = 0.0
        weighted_sum = 0.0
        for deduction, _, config_id in usable:
            w = _weight_for(config_id)
            weighted_sum += deduction * w
            total_weight += w

        final_deduction = weighted_sum / total_weight if total_weight > 0 else (
            sum(x[0] for x in usable) / len(usable)
        )
        final_deduction = max(0.0, min(final_deduction, mx))

        # 文字：取权重最高的模型的输出；同权取第一次出现的
        best_weight = -1.0
        best_run = usable[0][1]
        for _, run, config_id in usable:
            w = _weight_for(config_id)
            if w > best_weight:
                best_weight = w
                best_run = run

        out = dict(best_run)
        out["score_deduction"] = final_deduction
        out["grading_vote_aggregation"] = "weighted_mean"
        out["grading_vote_count"] = len(runs)
        out["grading_vote_usable_count"] = len(usable)
        out["grading_vote_model_count"] = len({cid for _, _, cid in usable})
        out["grading_rounds"] = len(runs)
        return out

    async def grade_section(
        self,
        prompt_template: str,
        section_content: str,
        vote_enabled: Optional[bool] = None,
        vote_count: Optional[int] = None,
        extra_clients: Optional[list] = None,
        model_weights: Optional[dict] = None,
        **kwargs
    ) -> Dict:
        temp = self._grading_temperature()
        max_score = float(kwargs.get("max_score", 10.0) or 10.0)

        # 未显式指定时，回退到 settings.GRADE_SECTION_VOTE_ATTEMPTS（向后兼容旧配置）
        explicit_vote = vote_enabled is not None
        if vote_enabled is None:
            cfg_attempts = int(getattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 1) or 1)
            vote_enabled = cfg_attempts > 1
            if vote_count is None:
                vote_count = cfg_attempts

        if not vote_enabled:
            return await self._grade_section_once(prompt_template, section_content, temperature=temp, **kwargs)

        if extra_clients:
            # 不同模型模式：每个模型各调用 1 次
            all_clients = [(None, self)] + list(extra_clients)
            coros = [
                client._grade_section_once(prompt_template, section_content, temperature=temp, **kwargs)
                for _, client in all_clients
            ]
            runs = await asyncio.gather(*coros)
            return self._merge_multi_model_votes(
                list(runs), max_score,
                all_clients=all_clients,
                model_weights=model_weights or {},
            )
        else:
            # 同一模型模式：调用 N 次取均值
            n_vote = max(2, min(5, int(vote_count) if vote_count else 2))
            coros = [
                self._grade_section_once(prompt_template, section_content, temperature=temp, **kwargs)
                for _ in range(n_vote)
            ]
            runs = await asyncio.gather(*coros)
            # 前端显式开启投票时按均值聚合；旧配置（settings 触发）沿用原来的 auto（≥3 取中位数）
            if explicit_vote:
                return self._merge_grade_section_votes(
                    list(runs), max_score, agg_mode="mean", use_first_text=True,
                )
            return self._merge_grade_section_votes(
                list(runs), max_score, agg_mode="auto", use_first_text=False,
            )

    async def _grade_section_with_tool_loop(
        self,
        prompt: str,
        section_content: str,
        temperature: float,
    ) -> Optional[str]:
        messages: List[Dict[str, Any]] = [{"role": "user", "content": prompt}]
        interval = (
            float(self.request_interval_seconds)
            if self.request_interval_seconds is not None
            else float(getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 0.5))
        )
        max_rounds = 8
        for _ in range(max_rounds):
            msg = await self.chat_completion_assistant_message(
                messages,
                temperature=temperature,
                tools=GRADING_SECTION_TOOLS,
                tool_choice="auto",
            )
            if not msg:
                return None
            messages.append(_grading_assistant_api_dict(msg))
            tool_calls = msg.get("tool_calls") or []
            if isinstance(tool_calls, list) and tool_calls:
                for tc in tool_calls:
                    if not isinstance(tc, dict):
                        continue
                    tc_id = tc.get("id") or ""
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    name = (fn or {}).get("name") or ""
                    args = (fn or {}).get("arguments")
                    if not isinstance(args, str):
                        args = "" if args is None else str(args)
                    if name in ("count_characters", "count_reference_entries"):
                        payload = _execute_grading_tool(name, args, section_content)
                    else:
                        payload = json.dumps(
                            {"error": f"批改仅提供 count_characters / count_reference_entries，收到: {name}"},
                            ensure_ascii=False,
                        )
                    messages.append(
                        {"role": "tool", "tool_call_id": tc_id, "content": payload}
                    )
                if interval > 0:
                    await asyncio.sleep(interval)
                continue
            content = msg.get("content")
            if isinstance(content, str) and content.strip():
                return content.strip()
        logger.warning("章节批改：工具对话轮次用尽仍未得到模型正文")
        return None

    async def _grade_section_once(
        self,
        prompt_template: str,
        section_content: str,
        *,
        temperature: float,
        **kwargs
    ) -> Dict:
        """
        章节批改（单评分模型）：同一评分阶段内可走多轮函数调用，最终以一条模型正文输出；grading_rounds 恒为 1。
        """
        section_type = kwargs.get("section_type", "未知章节")
        logger.debug(f"准备批改章节: {section_type}, 内容长度: {len(section_content)} 字符")

        prompt = self._compose_grading_user_prompt(prompt_template, section_content, **kwargs)
        max_score = float(kwargs.get("max_score", 10.0) or 10.0)

        logger.info("章节批改：section=%s tools=auto", section_type)
        response_text = await self._grade_section_with_tool_loop(
            prompt, section_content, temperature
        )
        if not response_text:
            raise Exception("Empty response from LLM")

        parsed = self._parse_grading_response(response_text)
        result = (
            self._parse_grading_json_payload(parsed, max_score) if parsed is not None else None
        )
        grading_rounds = 1

        interval = (
            float(self.request_interval_seconds)
            if self.request_interval_seconds is not None
            else float(getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 0.5))
        )
        if result is None and getattr(settings, "GRADE_SECTION_JSON_RETRY_ONCE", True):
            logger.warning("章节批改：输出未通过 JSON 校验，重试一次 section=%s", section_type)
            if interval > 0:
                await asyncio.sleep(interval)
            prompt_retry = f"{prompt}{_GRADE_JSON_RETRY_HINT_SUFFIX}"
            response_text2 = await self._grade_section_with_tool_loop(
                prompt_retry, section_content, temperature
            )
            grading_rounds = 2
            if response_text2:
                response_text = response_text2
                parsed = self._parse_grading_response(response_text)
                result = (
                    self._parse_grading_json_payload(parsed, max_score)
                    if parsed is not None
                    else None
                )

        result = self._finalize_grading_result(result, response_text, grading_rounds, max_score)
        if grading_rounds > 1:
            result["grading_json_retry_used"] = True
        console_logger.info(
            "[LLM] 章节批改完成: %s, 扣分: %s",
            section_type,
            result.get("score_deduction", 0),
        )
        return result

    async def batch_grade_sections(
        self,
        sections: Dict[str, str],
        prompt_templates: Dict[str, str],
        **kwargs
    ) -> Dict[str, Dict]:
        """批改多个章节：GRADE_SECTIONS_MAX_CONCURRENT=1 时串行并保留章节间间隔；>1 时并行（受信号量限制）。"""
        results: Dict[str, Dict] = {}
        interval = self.request_interval_seconds if self.request_interval_seconds is not None else getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 0.5)
        min_interval = max(0.0, float(interval))
        section_max_scores = kwargs.get("section_max_scores", {})
        extra_kwargs = dict(kwargs)
        extra_kwargs.pop("section_max_scores", None)
        extra_kwargs.pop("max_score", None)

        max_conc = max(1, int(getattr(settings, "GRADE_SECTIONS_MAX_CONCURRENT", 1) or 1))

        if max_conc <= 1:
            for section_key, section_content in sections.items():
                if section_key not in prompt_templates:
                    continue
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
                        "[LLM] 章节批改完成: %s, 扣分: %s",
                        section_key, result.get("score_deduction", 0)
                    )
                except Exception as e:
                    logger.error(f"章节评分失败: {section_key}, 错误: {str(e)}", exc_info=True)
                    results[section_key] = {
                        "score_deduction": None,
                        "reason": f"批改失败: {str(e)}",
                        "suggestion": "请手动检查此部分",
                        "examples": [],
                        "grading_failed": True,
                    }
                if min_interval > 0:
                    await asyncio.sleep(min_interval)
            return results

        sem = asyncio.Semaphore(max_conc)

        async def run_section(section_key: str, section_content: str) -> None:
            async with sem:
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
                        "[LLM] 章节批改完成: %s, 扣分: %s",
                        section_key, result.get("score_deduction", 0)
                    )
                except Exception as e:
                    results[section_key] = {
                        "score_deduction": None,
                        "reason": f"批改失败: {str(e)}",
                        "suggestion": "请手动检查此部分",
                        "examples": [],
                        "grading_failed": True,
                    }
                    logger.error(f"章节评分失败: {section_key}, 错误: {str(e)}", exc_info=True)

        keys_in_order = [k for k in sections if k in prompt_templates]
        await asyncio.gather(*(run_section(k, sections[k]) for k in keys_in_order))
        return results

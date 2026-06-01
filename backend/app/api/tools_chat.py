"""
通用对话 + Function Calling：多轮 tool_calls 直至模型输出最终文本。
"""
import asyncio
import copy
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.config import settings
from app.core.llm_integration.client import LLMClient
from app.database import get_db
from app.models.llm_config import UserLLMConfig
from app.utils.api_key_crypto import decrypt_api_key
from app.utils.llm_config_owner import llm_config_owner_user_id
from app.utils.logger import get_logger
from app.utils.text_tools import DEFAULT_TOOLS_CHAT_TOOLS, execute_registered_tool

router = APIRouter(prefix="/api/tools", tags=["tools"])
logger = get_logger("tools_chat")

_TOOLS_CHAT_MAX_TOOL_DEFS = 24
_TOOLS_CHAT_MAX_TOOLS_JSON_BYTES = 48 * 1024


class ToolsChatRequest(BaseModel):
    """与 OpenAI Chat Completions messages 结构一致；可含 system / user / assistant / tool。"""

    messages: List[Dict[str, Any]]
    tools: Optional[List[Dict[str, Any]]] = None
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tool_rounds: int = Field(default=8, ge=1, le=32)

    @model_validator(mode="after")
    def limit_custom_tools_size(self):
        if not self.tools:
            return self
        if len(self.tools) > _TOOLS_CHAT_MAX_TOOL_DEFS:
            raise ValueError(f"tools 数量不能超过 {_TOOLS_CHAT_MAX_TOOL_DEFS}")
        try:
            raw = json.dumps(self.tools, ensure_ascii=False)
        except (TypeError, ValueError):
            raise ValueError("tools 无法序列化为 JSON")
        if len(raw.encode("utf-8")) > _TOOLS_CHAT_MAX_TOOLS_JSON_BYTES:
            raise ValueError("tools 定义体积过大")
        return self


class ToolsChatResponse(BaseModel):
    content: str
    tool_rounds_used: int


def _build_default_llm_client(db) -> Optional[LLMClient]:
    try:
        uid = llm_config_owner_user_id(db)
        llm_config = (
            db.query(UserLLMConfig)
            .filter(UserLLMConfig.user_id == uid, UserLLMConfig.is_active == True)
            .first()
        )
        if not llm_config:
            return None
        api_key = decrypt_api_key(llm_config.api_key, settings.SECRET_KEY) or llm_config.api_key
        return LLMClient(
            api_key=api_key,
            api_base=llm_config.api_base,
            model=llm_config.model,
            timeout=llm_config.timeout,
            max_retries=llm_config.max_retries,
            request_interval_seconds=llm_config.request_interval_seconds,
        )
    except Exception as e:
        logger.warning("构建 LLM 客户端失败: %s", e, exc_info=True)
        return None


def _normalize_assistant_message(raw: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "role": raw.get("role") or "assistant",
        "content": raw.get("content"),
    }
    if raw.get("tool_calls"):
        out["tool_calls"] = raw["tool_calls"]
    return out


@router.post("/chat", response_model=ToolsChatResponse)
async def tools_chat(
    body: ToolsChatRequest,
    db: Session = Depends(get_db),
) -> ToolsChatResponse:
    """
    使用与「LLM 配置」同一归属用户的激活配置，执行可选的 tools（默认含 count_characters）。
    tools 传空列表表示不注册任何工具；省略 tools 时使用内置默认列表。
    """
    client = _build_default_llm_client(db)
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置可用的大模型（请启用 user_id=1 的 LLM 配置）",
        )

    messages: List[Dict[str, Any]] = copy.deepcopy(body.messages)
    if body.tools is None:
        tools_payload: Optional[List[Dict[str, Any]]] = list(DEFAULT_TOOLS_CHAT_TOOLS)
    elif len(body.tools) == 0:
        tools_payload = None
    else:
        tools_payload = body.tools

    interval = (
        client.request_interval_seconds
        if client.request_interval_seconds is not None
        else getattr(settings, "LLM_REQUEST_INTERVAL_SECONDS", 0.5)
    )
    min_interval = max(0.0, float(interval))

    tool_rounds = 0
    for _ in range(body.max_tool_rounds):
        kwargs: Dict[str, Any] = {"temperature": body.temperature}
        if tools_payload:
            kwargs["tools"] = tools_payload
            kwargs["tool_choice"] = "auto"

        assistant_raw = await client.chat_completion_assistant_message(messages, **kwargs)
        if not assistant_raw:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="大模型无有效响应",
            )

        assistant_msg = _normalize_assistant_message(assistant_raw)
        messages.append(assistant_msg)

        tool_calls = assistant_raw.get("tool_calls") or []
        if not isinstance(tool_calls, list) or len(tool_calls) == 0:
            final = assistant_raw.get("content")
            text = final if isinstance(final, str) else (str(final) if final is not None else "")
            return ToolsChatResponse(content=text.strip(), tool_rounds_used=tool_rounds)

        tool_rounds += 1
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            tc_id = tc.get("id") or ""
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            name = (fn or {}).get("name") or ""
            args = (fn or {}).get("arguments")
            if not isinstance(args, str):
                args = "" if args is None else str(args)
            payload = execute_registered_tool(name, args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": payload,
                }
            )

        if min_interval > 0:
            await asyncio.sleep(min_interval)

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"工具调用超过最大轮次 limit={body.max_tool_rounds}",
    )

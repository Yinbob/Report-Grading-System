import asyncio

import pytest

from app.core.llm_integration.client import LLMClient
from app.config import settings


def _run(coro):
    return asyncio.run(coro)


def test_judge_triggers_refine_when_need_refine_true(monkeypatch):
    # judge=true 时，应该触发一次模型1重评分（总调用数：1(grade1) + 1(judge) + 1(grade2)）
    monkeypatch.setattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 3, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请按要求输出 JSON。{section_content}"
    section_content = "章节正文：这是示例章节。"

    call_messages = []
    responses = [
        # 1) 模型1初次评分（基础字段合格）
        """
        {
          "score_deduction": 1,
          "reason": "理由说明足够长，包含了对问题的描述",
          "suggestion": "补充具体修改建议并给出可操作步骤",
          "confidence": 0.8
        }
        """,
        # 2) 模型2(judge)：认为需要重评
        """
        {
          "need_refine": true,
          "missing_items": ["缺少表格行数"],
          "uncertain_items": [],
          "suggestion_for_review": "请补充至少10行术语表格"
        }
        """,
        # 3) 模型1重评分（基础字段合格）
        """
        {
          "score_deduction": 1,
          "reason": "理由说明足够长，包含了对问题的描述",
          "suggestion": "补充具体修改建议并给出可操作步骤",
          "confidence": 0.8
        }
        """,
    ]

    async def fake_call_api(messages, temperature=0.3):
        call_messages.append(messages)
        return responses[len(call_messages) - 1]

    monkeypatch.setattr(client, "_call_api", fake_call_api)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert len(call_messages) == 3
    assert result["refine_attempts"] == 2  # 只统计模型1评分调用次数：grade1 + grade2
    assert result.get("grading_failed") is not True
    # refine prompt 中应包含 judge 指出的缺失项
    # 由于评分模型已只使用 user prompt（不再发送 system），messages[?] 里 user 在 index=0
    assert "缺少表格行数" in call_messages[2][0]["content"]


def test_refine_disabled_max_attempts(monkeypatch):
    # 接近关闭：只允许 1 次调用（即不进行反思第二轮）
    monkeypatch.setattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文：这是示例章节。"

    async def fake_call_api(messages, temperature=0.3):
        return '{"score_deduction": 1, "reason": "短", "suggestion": "好", "confidence": 0.8}'

    monkeypatch.setattr(client, "_call_api", fake_call_api)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert result["refine_attempts"] == 1


def test_parse_failure_fallback_to_text(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：输出 JSON 或可解释文本。{section_content}"
    section_content = "章节正文：示例章节。"

    text_response = "共扣：3分\n原因：内容缺少关键论述，未覆盖要求。\n建议：补充具体数据与分析。"

    async def fake_call_api(messages, temperature=0.3):
        return text_response

    monkeypatch.setattr(client, "_call_api", fake_call_api)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert result["score_deduction"] == 3
    assert result.get("grading_failed") is not True


def test_unparseable_text_marks_failed(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文：示例章节。"

    # 非 JSON：能抽到扣分>0，但 reason 过短 => 校验不合格 => grading_failed=True
    text_response = "共扣2分。原因：短"

    async def fake_call_api(messages, temperature=0.3):
        return text_response

    monkeypatch.setattr(client, "_call_api", fake_call_api)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert result.get("grading_failed") is True


def test_judge_does_not_trigger_refine_when_need_refine_false(monkeypatch):
    # judge=false 时，不应触发模型1重评分（总调用数：1(grade1) + 1(judge)）
    monkeypatch.setattr(settings, "GRADE_SECTION_MAX_REFINE_ATTEMPTS", 3, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请按要求输出 JSON。{section_content}"
    section_content = "章节正文：这是示例章节。"

    call_messages = []
    responses = [
        # 1) 模型1初次评分（基础字段合格）
        """
        {
          "score_deduction": 1,
          "reason": "理由说明足够长，包含了对问题的描述",
          "suggestion": "补充具体修改建议并给出可操作步骤",
          "confidence": 0.9
        }
        """,
        # 2) 模型2(judge)：不需要重评
        """
        {
          "need_refine": false,
          "missing_items": [],
          "uncertain_items": [],
          "suggestion_for_review": null
        }
        """,
    ]

    async def fake_call_api(messages, temperature=0.3):
        call_messages.append(messages)
        return responses[len(call_messages) - 1]

    monkeypatch.setattr(client, "_call_api", fake_call_api)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert len(call_messages) == 2
    assert result["refine_attempts"] == 1
    assert result.get("grading_failed") is not True


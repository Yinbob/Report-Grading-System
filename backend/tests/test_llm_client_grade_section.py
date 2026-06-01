import asyncio
import threading

from app.core.llm_integration.client import LLMClient
from app.config import settings


def _run(coro):
    return asyncio.run(coro)


def test_valid_grade_single_llm_call(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请按要求输出 JSON。{section_content}"
    section_content = "章节正文：这是示例章节。"

    call_count = {"n": 0}
    valid_json = """
        {
          "score_deduction": 1,
          "reason": "理由说明足够长，包含了对问题的描述",
          "suggestion": "补充具体修改建议并给出可操作步骤"
        }
        """

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        call_count["n"] += 1
        return {"role": "assistant", "content": valid_json}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["n"] == 1
    assert result["grading_rounds"] == 1
    assert result.get("grading_failed") is not True


def test_invalid_json_no_second_call(monkeypatch):
    """仅一次大模型调用；不再因形式校验触发二次请求。"""
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文：这是示例章节。"

    call_count = {"n": 0}
    bad_json = '{"score_deduction": 2, "reason": "短", "suggestion": "好"}'

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        call_count["n"] += 1
        return {"role": "assistant", "content": bad_json}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["n"] == 1
    assert result["grading_rounds"] == 1
    assert result.get("grading_failed") is not True
    assert result.get("score_deduction") == 2


def test_json_deduction_passthrough(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 1, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文：示例章节。"

    payload = (
        '{"score_deduction": 3, "reason": "内容缺少关键论述", '
        '"suggestion": "补充具体数据与分析", "details": []}'
    )

    call_count = {"n": 0}

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        call_count["n"] += 1
        return {"role": "assistant", "content": payload}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["n"] == 1
    assert result["score_deduction"] == 3
    assert result.get("grading_failed") is not True


def test_non_json_response_marks_unparseable(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 1, raising=False)
    monkeypatch.setattr(settings, "GRADE_SECTION_JSON_RETRY_ONCE", False, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文：示例章节。"

    text_response = "共扣2分。原因：短"

    call_count = {"n": 0}

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        call_count["n"] += 1
        return {"role": "assistant", "content": text_response}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["n"] == 1
    assert result.get("grading_failed") is True
    assert result.get("score_deduction") == 0


def test_grade_section_vote_merges_mean(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 2, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文。"

    payloads = [
        '{"score_deduction": 2, "reason": "a", "suggestion": "s", "details": []}',
        '{"score_deduction": 8, "reason": "b", "suggestion": "s", "details": []}',
    ]
    call_count = {"i": 0}
    _lock = threading.Lock()

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        with _lock:
            i = call_count["i"]
            call_count["i"] = i + 1
        return {"role": "assistant", "content": payloads[min(i, len(payloads) - 1)]}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["i"] == 2
    assert result.get("score_deduction") == 5.0
    assert result.get("grading_vote_count") == 2
    assert sorted(result.get("grading_vote_deductions") or []) == [2.0, 8.0]
    assert result.get("grading_rounds") == 2
    assert result.get("grading_vote_aggregation") == "mean"


def test_grade_section_vote_merges_median_with_three_runs(monkeypatch):
    monkeypatch.setattr(settings, "GRADE_SECTION_VOTE_ATTEMPTS", 3, raising=False)

    client = LLMClient(api_key="dummy")
    prompt_template = "评分标准：请输出 JSON。{section_content}"
    section_content = "章节正文。"

    payloads = [
        '{"score_deduction": 2, "reason": "a", "suggestion": "s", "details": []}',
        '{"score_deduction": 5, "reason": "b", "suggestion": "s", "details": []}',
        '{"score_deduction": 20, "reason": "c", "suggestion": "s", "details": []}',
    ]
    call_count = {"i": 0}
    _lock = threading.Lock()

    async def fake_chat(messages, temperature=0.7, tools=None, tool_choice=None):
        with _lock:
            i = call_count["i"]
            call_count["i"] = i + 1
        return {"role": "assistant", "content": payloads[min(i, len(payloads) - 1)]}

    monkeypatch.setattr(client, "chat_completion_assistant_message", fake_chat)

    result = _run(
        client.grade_section(
            prompt_template,
            section_content,
            section_type="测试章节",
            max_score=10.0,
        )
    )

    assert call_count["i"] == 3
    assert result.get("score_deduction") == 5.0
    assert result.get("grading_vote_aggregation") == "median"

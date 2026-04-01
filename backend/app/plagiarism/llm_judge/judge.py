import asyncio
import json
import time
from pathlib import Path
from typing import Optional
import concurrent.futures

from app.config import settings
from app.core.llm_integration.client import LLMClient
from app.core.prompt_config.loader import get_yaml_str
from app.plagiarism.exceptions import LLMJudgeError
from app.plagiarism.plagiarism_log import get_plagiarism_logger, layer_timer
from app.plagiarism.llm_judge.models import JudgementResult

logger = get_plagiarism_logger("llm_judge")

_LLM_JUDGE_PROMPTS = Path(__file__).resolve().parent / "prompts" / "judge.yaml"


def _parse_json_from_text(text: str) -> dict:
    text = text.strip()
    start = text.find("{")
    end = text.rfind("}") + 1
    if start >= 0 and end > start:
        return json.loads(text[start:end])
    raise LLMJudgeError("无法从回复中解析 JSON")


class LLMJudge:
    def __init__(
        self,
        llm_client: Optional[LLMClient] = None,
        max_retries: int = 3,
        semantic_cache_threshold: float = 0.95,
    ):
        """
        llm_client: 复用项目现有的 LLMClient（前端配置的大模型）
        如果未提供，将在调用时抛出 LLMJudgeError 并由上层降级处理。
        """
        self.llm_client = llm_client
        self.max_retries = max_retries
        self.semantic_cache_threshold = semantic_cache_threshold or settings.PLAGIARISM_LLM_SEMANTIC_CACHE_THRESHOLD
        self._cache: dict = {}
        self._call_count: dict = {}

    def _cache_key(self, source: str, target: str, mode: str) -> str:
        return f"{mode}:{hash(source[:500])}:{hash(target[:500])}"

    def _ensure_client(self) -> LLMClient:
        if not self.llm_client:
            raise LLMJudgeError("LLM 客户端未配置，无法执行第五层语义终审")
        return self.llm_client

    def judge(
        self,
        source: str,
        target: str,
        mode: str = "final_review",
    ) -> JudgementResult:
        """
        使用项目现有的 LLMClient 进行查重终审。
        这是一个同步方法，内部会在独立线程中通过 asyncio.run 调用异步 API。

        mode: 传入提示词【模式】占位符，须为 final_review（流水线终审）或 quick_screen（纯 LLM 快速查重）。
        """
        k = self._cache_key(source, target, mode)
        if k in self._cache:
            return self._cache[k]
        paper_id = "default"
        count = self._call_count.get(paper_id, 0)
        if count >= settings.PLAGIARISM_LLM_MAX_CALLS_PER_PAPER:
            return JudgementResult(similarity_score=0.5, reasoning="已达单篇最大调用次数", verdict="coincidence")

        client = self._ensure_client()

        with layer_timer(logger, "llm_judge"):
            prompt = get_yaml_str(_LLM_JUDGE_PROMPTS, "user_template").format(
                mode=mode,
                source=source,
                target=target,
            )
            messages = [
                {"role": "system", "content": get_yaml_str(_LLM_JUDGE_PROMPTS, "system")},
                {"role": "user", "content": prompt},
            ]

            last_err: Optional[Exception] = None
            for attempt in range(self.max_retries):
                try:
                    # 在同步环境中调用异步 LLMClient
                    # FastAPI 的 async 路由内可能已存在 running loop；此时不能直接 asyncio.run，否则会导致协程未 await 警告。
                    try:
                        asyncio.get_running_loop()
                        in_running_loop = True
                    except RuntimeError:
                        in_running_loop = False

                    if not in_running_loop:
                        raw = asyncio.run(client.call_api(messages, temperature=0.0))  # type: ignore[arg-type]
                    else:
                        # 在独立线程启动新事件循环执行协程，避免嵌套事件循环
                        def _call() -> str:
                            return asyncio.run(client.call_api(messages, temperature=0.0))  # type: ignore[arg-type]

                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                            raw = ex.submit(_call).result()
                    if not raw:
                        raise LLMJudgeError("LLM 返回空结果")
                    data = _parse_json_from_text(raw)
                    v = (data.get("verdict") or "coincidence").lower().strip()
                    if v in ("抄袭", "plagiarism"):
                        v = "plagiarism"
                    elif v in ("意译", "改写", "paraphrase"):
                        v = "paraphrase"
                    else:
                        v = "coincidence"
                    result = JudgementResult(
                        similarity_score=float(data.get("similarity_score", 0)),
                        reasoning=str(data.get("reasoning", "")),
                        key_matches=list(data.get("key_matches", []) or []),
                        verdict=v,
                    )
                    self._call_count[paper_id] = count + 1
                    if result.similarity_score >= self.semantic_cache_threshold:
                        self._cache[k] = result
                    return result
                except Exception as e:
                    last_err = e
                    time.sleep(2 ** attempt)
            raise LLMJudgeError(f"重试 {self.max_retries} 次后仍失败: {last_err}", cause=last_err)

    def set_paper_id(self, paper_id: str) -> None:
        self._call_count["default"] = self._call_count.get(paper_id, 0)

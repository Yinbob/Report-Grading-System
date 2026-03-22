from typing import List
from typing import Literal
from pydantic import BaseModel, Field


VerdictType = Literal["plagiarism", "paraphrase", "coincidence"]


class JudgementResult(BaseModel):
    similarity_score: float = Field(ge=0, le=1)
    reasoning: str = ""
    key_matches: List[str] = Field(default_factory=list)
    verdict: VerdictType = "coincidence"

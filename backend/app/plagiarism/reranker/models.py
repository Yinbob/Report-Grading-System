from pydantic import BaseModel


class RerankResult(BaseModel):
    text: str
    score: float
    index: int = 0
    # query chunks 命中导致 max score 的那个块
    query_chunk_index: int = 0
    query_chunk_text: str = ""

from typing import Optional
from pydantic import BaseModel


class SearchResult(BaseModel):
    paper_id: str
    para_index: int
    text: str
    score: float
    para_type: Optional[str] = None

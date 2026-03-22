from typing import Literal
from pydantic import BaseModel


SentenceType = Literal["body", "reference", "formula", "footnote", "code"]


class Sentence(BaseModel):
    text: str
    position: int
    type: SentenceType = "body"
    paper_id: str = ""

    def __hash__(self):
        return hash((self.paper_id, self.position, self.text))

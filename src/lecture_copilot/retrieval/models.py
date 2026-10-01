from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from lecture_copilot.context.models import ContextEvidence


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=300)
    expected_version: int = Field(ge=1)
    limit: int = Field(default=10, ge=1, le=20)
    include_candidates: bool = False

    @field_validator("query")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query cannot be blank")
        return value.strip()


class RetrievalHit(BaseModel):
    category: Literal["topics", "glossary", "acronyms", "formulas"]
    item_index: int
    label: str
    value: str
    status: Literal["confirmed", "candidate", "extracted"]
    original_label: str
    original_value: str
    evidence: list[ContextEvidence]
    score: int = 0
    matched_tokens: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    course_id: UUID
    course_version: int
    content_fingerprint: str
    retriever_name: str = "lexical-v1"
    query: str
    total_matches: int
    hits: list[RetrievalHit]


class PhraseHintsResponse(BaseModel):
    course_id: UUID
    course_version: int
    content_fingerprint: str
    phrases: list[str]
    warnings: list[str]

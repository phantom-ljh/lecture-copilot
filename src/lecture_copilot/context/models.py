from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from lecture_copilot.ingestion.models import SourceDocument, SourceLocator


class ContextEvidence(BaseModel):
    source_document_id: UUID
    element_id: UUID
    element_index: int = Field(ge=0)
    start_char: int = Field(ge=0)
    end_char: int = Field(ge=0)
    quote: str
    locator: SourceLocator
    additional_locators: list[SourceLocator] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_span(self) -> ContextEvidence:
        if self.end_char - self.start_char != len(self.quote):
            raise ValueError("evidence span must match the quote length")
        return self


class Topic(BaseModel):
    name: str
    section_path: list[str]
    evidence: list[ContextEvidence]


class GlossaryEntry(BaseModel):
    term: str
    definition: str
    extraction_rule: str
    review_required: bool = True
    evidence: list[ContextEvidence]


class AcronymEntry(BaseModel):
    acronym: str
    expansion: str
    review_required: bool = True
    evidence: list[ContextEvidence]


class FormulaEntry(BaseModel):
    text: str
    evidence: list[ContextEvidence]


class ContextSource(BaseModel):
    source: SourceDocument
    parser_name: str
    parser_version: str | None
    element_count: int = Field(ge=0)
    warnings: list[str]


class CourseContextPack(BaseModel):
    schema_version: str = "1"
    builder_name: str = "rule-based"
    builder_version: str = "0.1.0"
    content_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    course_id: UUID
    course_name: str
    sources: list[ContextSource]
    topics: list[Topic]
    glossary: list[GlossaryEntry]
    acronyms: list[AcronymEntry]
    formulas: list[FormulaEntry]
    asr_phrase_hints: list[str]
    warnings: list[str]

    @model_validator(mode="after")
    def validate_sources(self) -> CourseContextPack:
        ids = [source.source.id for source in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("context sources must have unique document IDs")
        for item in [*self.topics, *self.glossary, *self.acronyms, *self.formulas]:
            if not item.evidence:
                raise ValueError("every extracted item must have source evidence")
            if any(ref.source_document_id not in ids for ref in item.evidence):
                raise ValueError("context evidence must reference a context source")
        return self

from __future__ import annotations

from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, model_validator


class SourceFormat(StrEnum):
    PDF = "pdf"
    PPTX = "pptx"
    DOCX = "docx"
    XLSX = "xlsx"


class ElementKind(StrEnum):
    TITLE = "title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    FORMULA = "formula"
    IMAGE = "image"
    CAPTION = "caption"
    OTHER = "other"


class BoundingBox(BaseModel):
    left: float
    top: float
    right: float
    bottom: float

    @model_validator(mode="after")
    def validate_coordinates(self) -> BoundingBox:
        if self.left > self.right or self.top > self.bottom:
            raise ValueError("bounding box coordinates are inverted")
        return self


class SourceLocator(BaseModel):
    page_number: int | None = Field(default=None, ge=1)
    slide_number: int | None = Field(default=None, ge=1)
    sheet_name: str | None = None
    cell_range: str | None = None
    section_path: list[str] = Field(default_factory=list)
    bounding_box: BoundingBox | None = None
    coordinate_origin: str | None = None


class SourceDocument(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    filename: str
    source_format: SourceFormat
    media_type: str
    size_bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ParsedElement(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    source_document_id: UUID
    element_index: int = Field(ge=0)
    kind: ElementKind
    text: str = ""
    locator: SourceLocator = Field(default_factory=SourceLocator)
    additional_locators: list[SourceLocator] = Field(default_factory=list)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ParsedDocument(BaseModel):
    source: SourceDocument
    elements: list[ParsedElement] = Field(default_factory=list)
    parser_name: str
    parser_version: str | None = None
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_provenance(self) -> ParsedDocument:
        source_ids = {element.source_document_id for element in self.elements}
        if source_ids and source_ids != {self.source.id}:
            raise ValueError("all parsed elements must reference the parsed source document")

        indexes = [element.element_index for element in self.elements]
        if len(indexes) != len(set(indexes)):
            raise ValueError("parsed element indexes must be unique")

        return self

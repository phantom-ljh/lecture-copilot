import pytest
from pydantic import ValidationError

from lecture_copilot.ingestion.models import (
    BoundingBox,
    ElementKind,
    ParsedDocument,
    ParsedElement,
    SourceDocument,
    SourceFormat,
    SourceLocator,
)


def make_source(filename: str = "lecture-04.pptx") -> SourceDocument:
    return SourceDocument(
        filename=filename,
        source_format=SourceFormat.PPTX,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        size_bytes=1234,
        sha256="a" * 64,
    )


def test_parsed_element_preserves_slide_provenance() -> None:
    source = make_source()
    locator = SourceLocator(
        slide_number=18,
        section_path=["Standard Costing", "Labour Variance"],
    )

    element = ParsedElement(
        source_document_id=source.id,
        element_index=7,
        kind=ElementKind.TABLE,
        text="Labour efficiency variance",
        locator=locator,
        metadata={"rows": 4},
    )

    assert element.locator.slide_number == 18
    assert element.locator.section_path[-1] == "Labour Variance"
    assert element.metadata["rows"] == 4


def test_parsed_document_rejects_cross_document_provenance() -> None:
    source = make_source()
    other_source = make_source("other.pptx")
    element = ParsedElement(
        source_document_id=other_source.id,
        element_index=0,
        kind=ElementKind.PARAGRAPH,
        text="Wrong source",
    )

    with pytest.raises(ValidationError, match="parsed source document"):
        ParsedDocument(source=source, elements=[element], parser_name="test-parser")


def test_parsed_document_rejects_duplicate_indexes() -> None:
    source = make_source()
    elements = [
        ParsedElement(
            source_document_id=source.id,
            element_index=0,
            kind=ElementKind.PARAGRAPH,
            text="First",
        ),
        ParsedElement(
            source_document_id=source.id,
            element_index=0,
            kind=ElementKind.PARAGRAPH,
            text="Second",
        ),
    ]

    with pytest.raises(ValidationError, match="indexes must be unique"):
        ParsedDocument(source=source, elements=elements, parser_name="test-parser")


def test_bounding_box_rejects_inverted_coordinates() -> None:
    with pytest.raises(ValidationError):
        BoundingBox(left=10, top=5, right=2, bottom=20)

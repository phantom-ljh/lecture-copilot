import pytest
from pydantic import ValidationError

from lecture_copilot.ingestion.models import (
    BoundingBox,
    ElementKind,
    ParsedElement,
    SourceDocument,
    SourceFormat,
    SourceLocator,
)


def test_parsed_element_preserves_slide_provenance() -> None:
    source = SourceDocument(
        filename="lecture-04.pptx",
        source_format=SourceFormat.PPTX,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        size_bytes=1234,
        sha256="a" * 64,
    )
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


def test_bounding_box_rejects_inverted_coordinates() -> None:
    with pytest.raises(ValidationError):
        BoundingBox(left=10, top=5, right=2, bottom=20)

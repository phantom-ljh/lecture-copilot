import sys
from io import BytesIO
from types import ModuleType, SimpleNamespace

import pytest

from lecture_copilot.ingestion.docling_adapter import (
    DoclingDocumentParser,
    normalize_docling_document,
)
from lecture_copilot.ingestion.models import SourceDocument, SourceFormat
from lecture_copilot.ingestion.parser import DocumentParsingError, ParserDependencyError


def source(format: SourceFormat = SourceFormat.PDF) -> SourceDocument:
    return SourceDocument(
        filename=f"lecture.{format.value}",
        source_format=format,
        media_type="application/octet-stream",
        size_bytes=4,
        sha256="a" * 64,
    )


def prov(page: int = 1, origin: str = "BOTTOMLEFT") -> SimpleNamespace:
    return SimpleNamespace(
        page_no=page,
        bbox=SimpleNamespace(l=10, t=80, r=50, b=20, coord_origin=origin),
    )


def item(label: str, text: str = "", **kwargs) -> SimpleNamespace:
    return SimpleNamespace(
        label=label,
        text=text,
        self_ref=f"#/texts/{label}",
        prov=kwargs.pop("prov", [prov()]),
        **kwargs,
    )


def document(*items) -> SimpleNamespace:
    return SimpleNamespace(iterate_items=lambda: iter((element, 1) for element in items))


def test_kinds_hierarchy_unknown_labels_and_missing_provenance() -> None:
    parsed = normalize_docling_document(
        source(),
        document(
            item("title", "Accounting"),
            item("section_header", "Budget", level=1),
            item("section_header", "Variance", level=2),
            item("text", "Flexible budgets"),
            item("section_header", "Cash", level=1),
            item("formula", "A = L + E"),
            item("list_item", "Cash receipts"),
            item("caption", "Figure 1"),
            item("picture", prov=[]),
            item("future_label", "Keep unknown content", prov=[]),
        ),
        "test-version",
    )
    assert [e.kind.value for e in parsed.elements] == [
        "title",
        "heading",
        "heading",
        "paragraph",
        "heading",
        "formula",
        "list_item",
        "caption",
        "image",
        "other",
    ]
    assert parsed.elements[3].locator.section_path == ["Accounting", "Budget", "Variance"]
    assert parsed.elements[5].locator.section_path == ["Accounting", "Cash"]
    assert parsed.elements[8].locator.page_number is None
    assert parsed.elements[9].text == "Keep unknown content"
    assert parsed.elements[9].metadata["has_provenance"] is False
    assert parsed.parser_version == "test-version"
    assert [e.element_index for e in parsed.elements] == list(range(10))
    assert all(e.source_document_id == parsed.source.id for e in parsed.elements)


def test_cross_page_provenance_and_coordinate_origin_survive_serialization() -> None:
    parsed = normalize_docling_document(
        source(), document(item("text", "Spans pages", prov=[prov(2), prov(3, "TOPLEFT")]))
    )
    data = parsed.model_dump(mode="json")["elements"][0]
    assert data["locator"]["page_number"] == 2
    assert data["additional_locators"][0]["page_number"] == 3
    assert data["locator"]["coordinate_origin"] == "BOTTOMLEFT"
    assert data["additional_locators"][0]["coordinate_origin"] == "TOPLEFT"
    assert data["locator"]["bounding_box"] == {
        "left": 10.0,
        "top": 20.0,
        "right": 50.0,
        "bottom": 80.0,
    }


@pytest.mark.parametrize("format", list(SourceFormat))
def test_format_specific_locations(format: SourceFormat) -> None:
    parsed = normalize_docling_document(source(format), document(item("text", prov=[prov(4)])))
    element = parsed.elements[0]
    assert element.locator.slide_number == (4 if format is SourceFormat.PPTX else None)
    assert element.locator.page_number == (None if format is SourceFormat.PPTX else 4)
    if format is SourceFormat.XLSX:
        assert element.metadata["page_number_role"] == "worksheet_ordinal"
        assert element.locator.sheet_name is None
        assert element.locator.cell_range is None


def test_table_keeps_markdown_and_structured_cells() -> None:
    doc = document(
        item(
            "table",
            export_to_markdown=lambda doc: "| Assets | 100 |",
            data=SimpleNamespace(model_dump_json=lambda: '{"merged_cells":true}'),
        )
    )
    element = normalize_docling_document(source(), doc).elements[0]
    assert element.text == "| Assets | 100 |"
    assert element.metadata["table_data_json"] == '{"merged_cells":true}'


@pytest.mark.parametrize("format", [SourceFormat.PPTX, SourceFormat.XLSX])
def test_sections_do_not_leak_between_slides_or_worksheets(format) -> None:
    parsed = normalize_docling_document(
        source(format),
        document(
            item("title", "Previous unit", prov=[prov(1)]),
            item("text", "New unit without a heading", prov=[prov(2)]),
        ),
    )
    assert parsed.elements[1].locator.section_path == []


def mock_docling(monkeypatch, convert) -> None:
    for name in [
        "docling",
        "docling.datamodel",
        "docling.datamodel.base_models",
        "docling.document_converter",
        "docling.backend",
        "docling.backend.pypdfium2_backend",
    ]:
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    sys.modules["docling.datamodel.base_models"].DocumentStream = SimpleNamespace
    sys.modules["docling.datamodel.base_models"].InputFormat = SimpleNamespace(
        PDF="pdf",
        PPTX="pptx",
        DOCX="docx",
        XLSX="xlsx",
    )
    sys.modules["docling.backend.pypdfium2_backend"].PyPdfiumDocumentBackend = object
    sys.modules["docling.document_converter"].NativePdfFormatOption = SimpleNamespace
    sys.modules["docling.document_converter"].DocumentConverter = lambda **kwargs: SimpleNamespace(
        convert=lambda input, **limits: convert(input)
    )


def test_parser_reads_entire_stream_and_rewinds_without_closing(monkeypatch) -> None:
    def convert(input):
        assert input.name == "lecture.pdf"
        assert input.stream.read() == b"data"
        return SimpleNamespace(status="success", document=document(item("text", "Hello")))

    mock_docling(monkeypatch, convert)
    stream = BytesIO(b"data")
    stream.seek(2)
    parsed = DoclingDocumentParser().parse(source(), stream)
    assert parsed.elements[0].text == "Hello"
    assert stream.tell() == 0
    assert not stream.closed
    assert DoclingDocumentParser().supported_formats == frozenset(SourceFormat)


@pytest.mark.parametrize("status", ["failure", "partial_success", "pending"])
def test_incomplete_conversion_is_never_returned_as_success(monkeypatch, status) -> None:
    mock_docling(monkeypatch, lambda _: SimpleNamespace(status=status))
    stream = BytesIO(b"data")
    with pytest.raises(DocumentParsingError, match="did not complete"):
        DoclingDocumentParser().parse(source(), stream)
    assert stream.tell() == 0


def test_conversion_failure_has_safe_public_message_and_rewinds(monkeypatch) -> None:
    def convert(_):
        raise RuntimeError("private lecture content")

    mock_docling(monkeypatch, convert)
    stream = BytesIO(b"data")
    with pytest.raises(DocumentParsingError) as error:
        DoclingDocumentParser().parse(source(), stream)
    assert str(error.value) == "Docling could not parse this document"
    assert stream.tell() == 0


def test_optional_dependency_failure_is_actionable(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "docling", None)
    with pytest.raises(ParserDependencyError, match=r"lecture-copilot\[ingestion\]"):
        DoclingDocumentParser().parse(source(), BytesIO(b"data"))


def test_direct_parser_input_is_bounded_and_rewound(monkeypatch) -> None:
    mock_docling(monkeypatch, lambda _: pytest.fail("Converter must not run"))
    stream = BytesIO(b"too large")
    with pytest.raises(DocumentParsingError, match="input limit"):
        DoclingDocumentParser(max_bytes=4).parse(source(), stream)
    assert stream.tell() == 0

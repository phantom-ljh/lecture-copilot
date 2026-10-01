from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from typing import Any, BinaryIO

from lecture_copilot.ingestion.models import (
    BoundingBox,
    ElementKind,
    ParsedDocument,
    ParsedElement,
    SourceDocument,
    SourceFormat,
    SourceLocator,
)
from lecture_copilot.ingestion.parser import DocumentParsingError, ParserDependencyError

LABEL_KINDS = {
    "title": ElementKind.TITLE,
    "section_header": ElementKind.HEADING,
    "text": ElementKind.PARAGRAPH,
    "paragraph": ElementKind.PARAGRAPH,
    "list_item": ElementKind.LIST_ITEM,
    "table": ElementKind.TABLE,
    "formula": ElementKind.FORMULA,
    "picture": ElementKind.IMAGE,
    "caption": ElementKind.CAPTION,
}


def _value(value: Any) -> str:
    return str(getattr(value, "value", value))


def normalize_docling_document(
    source: SourceDocument, document: Any, parser_version: str | None = None
) -> ParsedDocument:
    """Translate Docling's public document API without leaking it into domain models."""
    elements: list[ParsedElement] = []
    sections: list[tuple[int, str]] = []
    scope_number: int | None = None
    for item, _ in document.iterate_items():
        if source.source_format in {SourceFormat.PPTX, SourceFormat.XLSX} and item.prov:
            current_scope = item.prov[0].page_no
            if current_scope != scope_number:
                sections = []
                scope_number = current_scope
        label = _value(item.label)
        kind = LABEL_KINDS.get(label, ElementKind.OTHER)
        text = getattr(item, "text", "")
        if kind is ElementKind.TABLE:
            text = item.export_to_markdown(doc=document)
        if kind is ElementKind.TITLE:
            sections = [(0, text)]
        elif kind is ElementKind.HEADING:
            heading_level = getattr(item, "level", 1)
            sections = [(level, name) for level, name in sections if level < heading_level]
            sections.append((heading_level, text))

        locators: list[SourceLocator] = []
        for provenance in item.prov:
            bbox = provenance.bbox
            locator = SourceLocator(
                section_path=[name for _, name in sections],
                bounding_box=BoundingBox(
                    left=min(bbox.l, bbox.r),
                    top=min(bbox.t, bbox.b),
                    right=max(bbox.l, bbox.r),
                    bottom=max(bbox.t, bbox.b),
                ),
                coordinate_origin=_value(bbox.coord_origin),
            )
            if source.source_format is SourceFormat.PPTX:
                locator.slide_number = provenance.page_no
            else:
                # For XLSX, Docling's page number is the worksheet ordinal.
                # Do not manufacture worksheet names or A1 cell addresses.
                locator.page_number = provenance.page_no
            locators.append(locator)

        metadata: dict[str, str | int | float | bool | None] = {
            "docling_label": label,
            "docling_ref": item.self_ref,
            "has_provenance": bool(locators),
        }
        if source.source_format is SourceFormat.XLSX:
            metadata["page_number_role"] = "worksheet_ordinal"
        if kind is ElementKind.TABLE:
            # Markdown alone loses merged-cell structure; retain the structured table.
            metadata["table_data_json"] = item.data.model_dump_json()
        elements.append(
            ParsedElement(
                source_document_id=source.id,
                element_index=len(elements),
                kind=kind,
                text=text,
                locator=locators[0]
                if locators
                else SourceLocator(section_path=[name for _, name in sections]),
                additional_locators=locators[1:],
                metadata=metadata,
            )
        )
    return ParsedDocument(
        source=source, elements=elements, parser_name="docling", parser_version=parser_version
    )


class DoclingDocumentParser:
    """Lazy optional adapter. No dependency imports or model downloads at app startup."""

    def __init__(self, max_pages: int = 200, max_bytes: int = 20 * 1024 * 1024) -> None:
        self.max_pages = max_pages
        self.max_bytes = max_bytes

    @property
    def supported_formats(self) -> frozenset[SourceFormat]:
        return frozenset(SourceFormat)

    def parse(self, source: SourceDocument, stream: BinaryIO) -> ParsedDocument:
        try:
            from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
            from docling.datamodel.base_models import DocumentStream, InputFormat
            from docling.document_converter import DocumentConverter, NativePdfFormatOption
        except ImportError as exc:
            raise ParserDependencyError(
                "Docling is unavailable; install lecture-copilot[ingestion]"
            ) from exc

        try:
            stream.seek(0)
            # Docling expects BytesIO; isolate it from the caller's upload stream.
            content = stream.read(self.max_bytes + 1)
            if len(content) > self.max_bytes:
                raise DocumentParsingError("Document exceeds the parser input limit")
            document_stream = DocumentStream(name=source.filename, stream=BytesIO(content))
            converter = DocumentConverter(
                allowed_formats=[
                    InputFormat.PDF,
                    InputFormat.PPTX,
                    InputFormat.DOCX,
                    InputFormat.XLSX,
                ],
                format_options={
                    InputFormat.PDF: NativePdfFormatOption(
                        backend=PyPdfiumDocumentBackend,
                    )
                },
            )
            result = converter.convert(
                document_stream,
                max_num_pages=self.max_pages,
                max_file_size=self.max_bytes,
            )
            if _value(result.status) != "success":
                raise DocumentParsingError("Docling did not complete document conversion")
            try:
                parser_version = version("docling-slim")
            except PackageNotFoundError:
                parser_version = None
            parsed = normalize_docling_document(source, result.document, parser_version)
            if source.source_format is SourceFormat.PDF:
                parsed.warnings.append("pdf_native_text_only")
            if not any(element.text.strip() for element in parsed.elements):
                parsed.warnings.append("no_text_extracted")
            return parsed
        except DocumentParsingError:
            raise
        except Exception as exc:
            raise DocumentParsingError("Docling could not parse this document") from exc
        finally:
            stream.seek(0)

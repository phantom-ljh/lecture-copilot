from __future__ import annotations

from typing import BinaryIO, Protocol

from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument, SourceFormat


class DocumentParser(Protocol):
    """Contract implemented by concrete document parsers such as Docling."""

    @property
    def supported_formats(self) -> frozenset[SourceFormat]:
        ...

    def parse(self, source: SourceDocument, stream: BinaryIO) -> ParsedDocument:
        ...


class UnsupportedDocumentParserError(RuntimeError):
    pass


class DocumentParsingError(RuntimeError):
    """A parser failed; public messages must not contain uploaded document content."""

    code = "parser_failed"


class ParserDependencyError(DocumentParsingError):
    """An optional parser dependency or model is unavailable."""

    code = "dependency_unavailable"


class ParserTimeoutError(DocumentParsingError):
    code = "parse_timeout"


class ParserOutputLimitError(DocumentParsingError):
    code = "result_too_large"

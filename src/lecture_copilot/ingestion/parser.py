from __future__ import annotations

from collections.abc import BinaryIO
from typing import Protocol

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

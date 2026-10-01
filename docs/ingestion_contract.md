# Ingestion Contract

## Purpose

The ingestion layer validates user-supplied course files and converts them into a common document model without losing where each extracted element came from.

## Supported source formats

Initial formats:
- PDF
- PPTX
- DOCX
- XLSX

These formats are validated before parser dispatch. Extension alone is not sufficient: PDF headers and Office ZIP container signatures are checked.

## Upload inspection

`POST /api/v1/ingestion/inspect`

The inspection endpoint:
- validates filenames
- rejects path-like filenames
- enforces the configured per-file size limit
- rejects empty files
- verifies basic container signatures
- computes SHA-256
- resets the upload stream after inspection
- reports accepted and rejected files independently

It does not persist course materials and does not parse document contents.

## Provenance model

Every parsed element points to one source document and can preserve:
- page number
- slide number
- sheet name
- cell range
- section hierarchy
- bounding box
- deterministic element index

`ParsedDocument` rejects elements that reference a different source document and rejects duplicate element indexes.

## Parser boundary

Concrete parsers implement the `DocumentParser` protocol. The application core does not depend directly on Docling.

Docling will be the first adapter, but it must remain replaceable.

## Privacy

User course materials must not be committed to the application repository. Later storage implementations must keep raw uploaded material separate from source code and derived metadata.

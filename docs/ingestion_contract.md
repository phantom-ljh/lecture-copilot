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

### Docling adapter (M1B)

`DoclingDocumentParser` implements the parser protocol and imports the optional
Docling runtime only when parsing is requested. Install it with
`python -m pip install -e '.[ingestion]'`. Constructing the adapter does not download
models or convert files. PDF conversion may require locally cached model artifacts.

The adapter normalizes text, headings, lists, formulas, captions, pictures and tables.
Unknown labels remain `other` with the original label and text. Table Markdown is
accompanied by `metadata.table_data_json` to preserve cell spans and structure.
Images retain their element and provenance; this stage does not extract image bytes
or interpret diagrams. Section paths reflect explicit titles and heading levels,
and reset between slides or worksheets.

The first location is `locator`; further locations are `additional_locators`.
PPTX locations use `slide_number`. PDF and DOCX use page numbers only when supplied
by Docling. XLSX uses Docling's worksheet ordinal in `page_number`, marked with
`metadata.page_number_role=worksheet_ordinal`; sheet names and A1 ranges remain
unset until reliable mapping is implemented. No missing location is invented.
Bounding boxes store normalized numeric intervals in the original coordinates;
`coordinate_origin` retains the origin convention. These are not necessarily
screen coordinates or pixels.

Only a complete conversion is returned. Failed or partial conversions raise
`DocumentParsingError`; absent dependencies raise `ParserDependencyError`.
The caller's stream is rewound after conversion and is never closed by the adapter.
The adapter uses an isolated in-memory stream, does not persist uploaded material,
and exposes generic error messages without document contents.

Verification currently covers deterministic converter doubles and a real
`docling-core` document with merged cells and multiple provenance entries. It does
not yet demonstrate end-to-end file conversion or OCR quality. The full Docling
runtime, synthetic PDF/PPTX/DOCX/XLSX smoke conversions and parse API are the next
milestone. `/inspect` remains an inspection endpoint only.

## Privacy

User course materials must not be committed to the application repository. Later storage implementations must keep raw uploaded material separate from source code and derived metadata.

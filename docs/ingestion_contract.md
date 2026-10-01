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
models or convert files. The current runtime uses `docling-slim` with Office backends
and the native PDF pipeline over PDFium; it does not use OCR or AI model weights.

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
The adapter uses an isolated in-memory stream and exposes generic error messages
without document contents. The HTTP service uses private temporary files inside a
per-document subprocess and removes them when parsing completes or fails.

Verification covers deterministic converter doubles, real `docling-core` documents
and generated PDF/PPTX/DOCX/XLSX files through the actual HTTP/subprocess/Docling
flow. It also covers image-only and damaged PDFs, mixed success/failure batches and
page-count rejection. This is basic extraction evidence, not an OCR or complex
document-quality benchmark. `/inspect` remains an inspection endpoint only.

### Parse API (M1C)

`POST /api/v1/ingestion/parse` accepts multipart `files` and returns:

```json
{"parsed": ["ParsedDocument objects"], "rejected": [
  {"filename": "file.pdf", "code": "parser_failed", "reason": "Safe error message"}
]}
```

Each file succeeds or fails independently; mixed batches return HTTP 200, with
per-file errors. Missing file fields return 422. Too many files return 413 without
starting any converters. Error codes: `invalid_file`, `parser_failed`,
`dependency_unavailable`, `parse_timeout`, `result_too_large`.

Default limits: 4 files per request, 20 MiB per file, 200 pages/slides/worksheets,
60 seconds per converter subprocess and 8 MiB of JSON per result. At most two
converter workers run at once per API process. Queue waiting is outside the
conversion timeout. A timed-out converter process is killed and reaped by
`subprocess.run`, before its temporary directory is removed. These limits do not
constitute a process memory sandbox or a transport-level upload limit; configure
the HTTP proxy/body limit and authentication before deploying for other users.

Office parsing also requires the appropriate OOXML root part and checks declared
ZIP expansion (100 MiB), member count (10,000) and encryption flags. This is a
preflight check, not a complete ZIP integrity check or an extraction sandbox.

Configure `LECTURE_COPILOT_PARSE_MAX_UPLOAD_MB`, `PARSE_MAX_FILES`, `PARSE_MAX_PAGES`
and `PARSE_TIMEOUT_SECONDS` (each with the same `LECTURE_COPILOT_` prefix).

Every native PDF result includes `pdf_native_text_only` in `warnings`: no layout
model, reliable reading-order reconstruction, OCR, table recognition or formula
recognition is performed for PDFs. Existing PDF text is retained as text elements.
`no_text_extracted` flags image-only, blank or otherwise text-free documents. Such
documents may return image elements but must not be treated as usable course text
without additional processing. Office table structure is supported; OCR and
diagram interpretation are not enabled for Office images either.

Development smoke verification:

```bash
python -m pip install -e '.[dev,smoke]'
python -m pytest -q
```

Both CI Python versions install the smoke extra and run generated-format tests.
Installing only `.[dev]` allows core tests without the conversion dependencies;
the real-file smoke module is skipped in that setup.

## Privacy

User course materials must not be committed to the application repository. Later storage implementations must keep raw uploaded material separate from source code and derived metadata.

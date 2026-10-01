# Course Context Contract — M2A

`POST /api/v1/context/build` takes a JSON object with `course` (the existing Course
model; at minimum a name) and `documents` (1–20 ParsedDocument objects returned by
the parse API). It returns a versioned CourseContextPack. It does not save files,
change Course status, run an LLM, translate text or correct speech.

## Grounded extraction

- Topics come only from explicit title/heading elements, preserving supplied
  section paths. This is a heading map, not a semantic topic inference engine.
- Glossary candidates come from paragraph/list lines using `Term: definition`,
  `Term：definition`, `Term means definition` or `Term is defined as definition`.
  English and Chinese terms are supported. Colon lines can be ambiguous, so every
  candidate remains `review_required=true`.
- Acronym candidates come from explicit `Long Form (ABC)` or `ABC (Long Form)`
  pairs whose word initials match. Hyphenated words are split for matching;
  function words may be included or omitted. Unpaired uppercase words, digit-based
  abbreviations and non-initial expansions are not inferred. Candidates require review.
- Formula entries retain only elements already labeled as formulas. Plain text
  equations are not classified or interpreted by this builder.

Every item has at least one evidence record: document ID, element ID/index, exact
quote and character range within the element, first location and all additional
locations. The builder never fills missing page numbers or source locations.
Evidence uses the submitted parsed text; this stateless endpoint cannot authenticate
that text against an original uploaded file. File hashes remain provenance metadata.

Matching terms and definitions merge their evidence. Conflicting definitions or
acronym expansions are retained separately and flagged in warnings. Original
spellings and definition text are preserved. The builder does not choose the
"correct" interpretation, generate missing definitions or apply domain knowledge.

## Pack contents and limits

The pack contains the supplied course ID/name, source inventory with parser
versions and warnings, topics, glossary, acronyms, formulas and deduplicated ASR
phrase hints. Hints come from extracted topics, terms and acronym pairs; this
does not establish improved ASR accuracy or enable any transcript correction.

`schema_version=1`, `builder_name=rule-based`, `builder_version=0.1.0`. The content
fingerprint hashes builder version, course name and ordered document content,
including parser metadata, warnings and provenance. It excludes generated document
and element UUIDs so re-parsing unchanged material does not create a new content
fingerprint. Evidence still carries the current input IDs. The builder remains stateless. M2C saved courses have a separate storage revision;
the extraction fingerprint does not change when a candidate is manually reviewed.

Limits: 20 documents, 20,000 elements and 1,000,000 text/metadata characters per
build. Explicit heading text is limited to 200 characters; definition/acronym lines
over 500 characters are skipped with warnings. ASR hints are limited to 200 phrases
of up to 120 characters each. These are extraction budgets, not a transport-level
JSON body or process-memory limit. Unknown input provenance, duplicate document IDs
and exceeded extraction budgets return HTTP 422.

Warnings also indicate missing readable text, missing explicit topics, conflicting
definitions/expansions, skipped long lines/headings and truncated hints. Parser
limitations such as native-PDF-only extraction remain on each source inventory item.

## Verification and next work

Deterministic fixtures cover accounting, physics, Chinese definitions, acronym
pair validation, conflict handling, exact evidence spans and multi-page locations,
fingerprint stability and input validation. A generated DOCX also exercises the
complete upload → parse → build API flow using the actual parsing worker.

Entity extraction, inferred course profiles, semantic topic mapping, table-derived
glossary entries and OCR remain future work. M2B/M2C supply the upload UI, saved
packs and manual review; see [the saved-course contract](course_storage.md).

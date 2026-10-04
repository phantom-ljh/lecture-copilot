# Whole classroom saved-Chinese search and catch-up (M4N)

Open a closed classroom recording, select its ASR language collection, then choose
“已保存中文译文” in the classroom search panel. Search a literal Chinese term such
as “折旧”, or leave the query blank to browse saved bilingual chunks. Only existing
translations are read: search never starts ASR, translation, correction or a model
call. The selected ASR collection remains separate (`en`, `auto` or `zh`); the
current translator supports English originals to simplified Chinese.

Each result shows the full saved translation and corresponding untouched original
transcript, with a button to replay its original audio chunk. Translation text has
no sentence-level alignment. Displayed times are explicitly the whole audio chunk:
`start_sample / 16000` through `(start_sample + sample_count) / 16000`. Optional
half-open time ranges include overlapping chunks and retain complete bilingual
text, with a boundary disclosure. A hit never invents a translated sentence time.
Numeric-review and original timestamp-recovery flags remain visible; they do not
establish translation accuracy. Interrupted recordings remain marked.

## API and evidence

`POST /api/v1/captures/{capture_id}/translations/search` accepts the same bounded
request as [original search](classroom_search.md): language, query, optional time
range, offset, limit and optional expected snapshot SHA-256. Query maximum is 200
characters, with outer Python whitespace removed; controls and invalid Unicode
are rejected. Match within one full translated chunk, with only ASCII A–Z ignoring
case. It does not join adjacent chunks or perform semantic retrieval. Results are
ordered by audio sequence; each matching chunk counts once.

The schema-1 `classroom_translation_search` response includes:

- `alignment: whole-audio-chunk-v1`, capture and normalized request;
- complete translation coverage, including missing transcripts, empty recognition,
  unsupported language/text, pending translation and completed translation;
- at most 25 hits with original/translation hashes, full translated text, audio
  bounds, boundary/recovery flags and numeric-review requirement;
- full original transcripts and saved translations for only the returned hits.

One SQLite read transaction checks all saved sources and translations, even when
they do not match, lie outside the requested time range or follow a filled page.
It reuses the persisted source/audio/checksum validation and numeric-review
consistency checks. The snapshot digest covers sorted compact JSON of
`{capture, language, coverage, alignment}`. Completing another transcript or
translation changes coverage and invalidates old pagination (409). A concurrent
commit cannot mix into the current read snapshot. Fingerprints establish
consistency, not signed authenticity or independently verified speech accuracy.

The browser verifies coverage shape, order and bounds, each hit against its
complete original/translation evidence, source-text fingerprints, chunk times,
projection flags and the snapshot metadata digest before display or export.
Counts on unreturned chunks remain server-derived, bounded by completed coverage.
Private speech is assigned with `textContent`; it is never interpreted as HTML.

## Bounds, cancellation and exports

Stored original-plus-translation JSON is checked against a combined 32 MiB scan
budget before decoding. Response JSON is bounded to 8 MiB; a smaller page can
reduce response size, but cannot bypass the whole-collection scan budget. A
recording contains at most 240 audio chunks. Excess budgets return 413 without
partial results; corrupt evidence fails closed, missing captures return 404,
open captures/stale snapshots return 409, invalid requests/ranges return 422.
All private responses, including errors, use `Cache-Control: no-store`.

The shared UI has a 60-second request bound and an explicit cancel control. Late
or cancelled results are never displayed/exported. Query, time range, page size,
ASR collection, search scope or recording changes clear the old result. Conflicting
classroom controls are disabled while waiting. Reloading can read saved results
without an available native model.

Download contains the validated current page, full source transcripts/translations
and complete coverage. It contains private classroom speech and is not a whole-
class export or archive-import format. Original audio remains separately stored.

Tests use generated audio and synthetic ASR/translation fixtures for backend
persistence, full validation, bounds, time ranges, concurrent snapshot consistency,
privacy, cross-runtime provenance and browser pagination/cancel/replay/export.
They do not measure native translation quality, Indian-English accuracy or latency.

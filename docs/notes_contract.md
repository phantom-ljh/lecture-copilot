# Source-preserving excerpts and catch-up — M7D

## Workspace

After the complete recording is transcribed, **课堂原文摘录 · 按时间补听** offers:

- **完整录音重点摘录**: select up to 3, 6 or 12 native ASR segments.
- **我错过了某个时段**: choose start/end seconds within the decoded audio duration.
- **定位回放**: seek the existing original recording to a selected segment's start.
- **下载摘录与原文 JSON**: export selected segments together with the full source
  transcript, course snapshot and timestamp-recovery evidence, if present.

This version quotes whole original segments, with their exact whitespace, numbers,
negation, punctuation and time bounds. It does not paraphrase, translate, supply
course facts or infer what a teacher intended. The source can still contain ASR
errors. Selection is a heuristic, not a guarantee of important-point coverage.
The UI states eligible/selected/omitted segment counts and retains the full transcript.

Only manual/final complete-recording snapshots enter this panel. Rolling provisional
windows are not stitched or treated as a complete lecture. Changing range/count,
cancelling, replacing or clearing the transcript, changing language, and navigation
invalidate pending results and exports. Ignored-abort/late responses cannot restore
old excerpts. The wait is capped at 10 seconds; cancellation stops client waiting.
Audio remains in page memory; download it before refreshing. Completed transcript
and excerpt snapshots can now be saved explicitly through [classroom archives](session_archives.md).

## API and provenance contract

`POST /api/v1/notes/extract` accepts:

| Field | Rule |
| --- | --- |
| `transcript` | Valid complete `TranscriptionResult`; existing raw-text/order/duration checks apply |
| `request_id` | UUID; generated if omitted, echoed in result |
| `time_range` | Optional `{start_seconds, end_seconds}`; defaults to `[0, duration)` |
| `max_highlights` | Strict integer 1–12, default 6 |

A range must be finite, nonnegative, nonempty and inside decoded audio duration.
The full transcript serialization, including audit metadata, must be valid UTF-8
and at most 2 MiB, matching the ASR worker output budget. The existing 5000-segment,
10000-character-per-segment and 200000-character raw-text bounds remain intact.
These are validation bounds after request parsing, not transport-body limits.

The response includes schema/method identifiers, request ID, original audio
filename/size/SHA256, exact raw-text SHA256, language, audio duration, course snapshot,
selected range, coverage counts, highlights and warning codes. Each highlight
contains a zero-based source segment index, exact text/timestamps and a
`crosses_requested_boundary` flag. Fingerprints bind supplied data; they do not
authenticate ASR accuracy, audio content or teacher statements.

Ranges are half-open: a segment ending at the start or starting at the end is
excluded. A zero-duration point segment is eligible only when its point is inside.
Segments overlapping a boundary are included intact and explicitly marked; their
text/timestamps are not clipped. The existing ASR end-time tolerance still applies,
so a full-range excerpt can also carry a boundary warning. No word-level alignment
or assumption that a segment is a complete sentence is introduced here.

Empty source speech returns no highlights and `no_speech`. A nonempty transcript
with no eligible segments returns `no_segments_in_range`, which does not claim the
underlying recording was silent. Original rejected timestamp attempts remain in
the source export and are not candidates for excerpts.

The API keeps an independent deep source snapshot before invoking the replaceable
`NotesExtractor`. It verifies output types, source identity/hash, course/range,
coverage counts, unique ordered indices, exact text/timestamps and warning codes.
A faulty extractor returns 502 instead of invented or altered content. Browser
verification repeats these checks against the submitted snapshot before rendering
or exporting. Text is rendered with `textContent`, including HTML-looking source.
Malformed input returns sanitized 422 errors; successful/error responses request
`Cache-Control: no-store`. No new database retention or external model service is used.

## Selection policy and limits

`time-buckets-lexical-v1` divides the requested time span into up to
`max_highlights` buckets and selects the highest-scoring eligible segment from
nonempty buckets. Remaining slots are filled by score. Output follows source order;
index resolves equal-score ties deterministically. Repeated original segments are
retained as separate source segments; no duplicate speech is silently removed.

Scores use segment-level token recurrence (capped at four), English stop-word
filtering, a small set of English markers and visible numeric characters. This is
linear token processing plus bounded top-k selection for remaining slots; there is no quadratic
pairwise semantic comparison or generated prose. Chinese/other-language text is
preserved, but English markers/tokenization have not been benchmarked for those
languages. Long coarse ASR segments can produce long excerpts. Sparse timestamps
and weak lexical evidence can produce poor selections. Absence from an excerpt
must not be interpreted as absence from the lecture.

Abstractive summaries, topic inference, real-time catch-up, course-grounded
correction, cross-window stitching and longer durable sessions remain pending.

## Verification

Deterministic core tests cover amounts/negation, exact source retention, time
coverage/ties, gaps/silence, half-open/point/boundary semantics, Chinese/Unicode/HTML,
recovery/course evidence, malformed/over-budget input and hostile extractors.
Node tests verify browser-client cases including corrupted references, request
identity, warnings, cross-origin configuration and an abort-ignoring response.
Chromium exercises the real notes API behind an explicitly labeled ASR double:
full/range excerpts, source export, recording seek, unsafe-looking text, mobile
wrapping, failure/retry, tampered responses and invalidation/late-response behavior.

A real local tiny.en ASR-to-API smoke generated 17.2215 seconds of FFmpeg flite
accounting speech. Five native segments produced three full-range excerpts and
three catch-up excerpts. All selected text and timestamps match the native source
exactly. The [saved evidence](../benchmarks/notes_native_smoke.json) preserves the
native misrecognition “less five years” rather than replacing it with the reference
“lasts five years”. This is functional evidence, not an accuracy, importance-coverage
or accent benchmark, and does not establish that all short ASR failures are fixed.

## Course references — M7E

The optional **关联录音开始时的课件依据** checkbox uses the transcript's captured
course snapshot. It is disabled without a bound course, defaults off and does not
switch to the currently open course. `NotesRequest.link_course` is a strict boolean.
When enabled, the API loads the saved course and checks course ID/version/name and
original content fingerprint. Missing courses return 404; stale or mismatched
snapshots return 409. Users can uncheck the option to keep ordinary excerpts, or
reopen the course and record again. A concurrent review after loading does not
relabel the captured response: evidence is a point-in-time loaded course snapshot.

`course_links` is null when not requested. Otherwise `exact-label-v1` returns the
captured course binding, source manifests for displayed evidence, and one match
group per excerpt. Only confirmed glossary/acronym entries and extracted headings/
formulas are eligible. Matching uses NFKC, lowercase and collapsed whitespace.
Complete labels of 2–120 Unicode characters must occur in the ASR segment;
non-Chinese alphanumeric edges require word boundaries. There is no fuzzy or
semantic matching. Chinese labels can occur within longer Chinese runs.

Confirmed entries are shown before extracted entries; longer labels break ties,
then stable source order. Each excerpt includes at most three entries and an
explicit omitted count. Scores are zero: no semantic relevance or confidence is
claimed. Reviewed labels/values, original extracted labels/values, exact source
quotes and all saved locations remain separate. A renamed confirmed label does
not match its obsolete original label. Unconfirmed candidates are excluded.

This is a reading reference, not verification that the lecturer used the same
meaning or made a correct claim. A negative sentence can still link a named term.
Missed labels, ASR mistakes, ambiguous short terms, missing locations and incomplete
course parsing remain possible. Neither ASR text nor Chinese translation is changed.

The API owns evidence linking; a replaceable notes extractor cannot inject course
references. At most 2000 eligible entries are processed, with compiled patterns and
one normalized text per excerpt. The augmented result is capped at 2 MiB; budget
failures return 413 with an option to retry without links. The browser checks bound
course identity, segment mapping, label occurrence, permitted statuses, source
references, quote spans and locator structure before display/export. It trusts the
local saved-course evidence; it does not independently authenticate uploaded files
or establish factual truth. Requests remain local and responses use `no-store`.

Tests cover label boundaries, normalization, negative speech, reviewed renames,
original evidence/multiple pages, candidate exclusion, output limits, missing/stale
courses and plain-excerpt fallback. Node checks include corrupt course bindings,
labels, statuses, references, spans and segment indices. Chromium uses a synthetic
saved course and an ASR double with the real linking API to verify source display,
HTML-safe quotes, export and version-conflict recovery.

## Deterministic efficiency and matching checks — M7F

Sparse-bucket filling uses a bounded heap of at most 12 slots; full buckets skip
the remaining-score scan. Course entries are ranked once per request. Serialization
sizes are reused within that request while every displayed occurrence still counts
toward the evidence budget. Each match retains an independent deep copy; changing
one returned quote cannot change another excerpt or the saved course. Entry
enumeration stops at 2001 to reject the 2000-entry limit without materializing the
whole eligible iterator. Matching still scans each accepted entry per excerpt;
this is not a semantic or inverted index.

The browser uses an explicit whitespace set matching Python `str.split`, including
NEL (U+0085) and U+001C–U+001F, and excluding BOM (U+FEFF). Shared JSON fixtures
exercise the Python matcher and browser verifier with the same labels and speech.
Source text and quotes remain untouched; only matching normalization changes.

Seeded dense/sparse/tied selection tests compare bounded filling against full-sort
filling. Course tests compare ranking, evidence and omitted counts against an
independent per-excerpt reference, and check repeated evidence charges and mutation
isolation. A synthetic timing comparison checks complete output equality on every
sample. See [recorded timings](../benchmarks/notes_efficiency.json).
These timings cover extraction/linking in one Python process, excluding request
validation, I/O and ASR, and do not establish lecture accuracy or end-to-end latency.
The recorded 2000-entry repeated-match cases save about 21–28% of processing time.
Single-excerpt results are close to baseline; the unmatched case is about 2% slower
because preparation/ranking still occurs. This is a workload tradeoff, not a claim
that every request becomes faster. Timing differences vary with the host and run.

To reproduce against a checkout of the recorded baseline commit:

```sh
python tools/benchmark_notes_efficiency.py \
  --baseline-root /path/to/baseline-checkout \
  --baseline-ref 110526d041ae2e999539319b5bbc940b76f6564d \
  --repeats 25 --output /tmp/notes_efficiency.json
```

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
Audio and exports remain in page memory; download them before refreshing.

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
linear token processing plus at most a 5000-segment sort; there is no quadratic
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
Node tests verify 20 browser-client cases including corrupted references, request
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

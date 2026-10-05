# M4I — durable chunk transcripts and a resumable classroom queue

M6B adds explicit [confirmed-course-term binding](asr_course_hints.md#m6b-durable-whole-class-binding)
before English recognition. Captures retain the exact `decoding_hints` recipe and every
English receipt must match it. Without binding, the first English attempt fixes the
unprompted choice, including failed attempts. Course edits/deletion and refresh/resume
cannot switch a capture's choice. Automatic/Chinese recognition remains unprompted.
This does not correct saved raw text or establish measured recognition improvements.

After stopping a classroom capture (or explicitly marking an abandoned one interrupted),
the **整堂课原始文字** panel can explicitly generate the stored audio chunks in order.
Each chunk retains a separate immutable raw `TranscriptionResult`. This is an ordered
classroom collection, not a five-minute transcript stretched to fit a longer lecture.
It neither supplies live captions during capture nor translates/summarizes the class.

## Queue and recovery

The page owns a serial queue for one captured snapshot and requested language. It first
reads saved progress and skips completed chunks. Each subsequent request references
already stored server audio; it does not re-upload the recording. The queue stops at
the first failure and keeps all previously committed results. A refreshed page can
read those results and explicitly continue missing chunks. No recognition queue runs
automatically after navigation, and no durable background job scheduler is implied.

Stopping the queue aborts this page's wait and prevents subsequent requests. The current
server inference may finish and commit; refresh progress to check. Server restart can
lose in-flight inference, but committed results remain available. Lost replies are safe
to retry: an existing result is returned without re-decoding that audio/language.

By default the capture must be closed to establish an immutable chunk sequence.
An explicitly bound live plan permits only full committed chunks while open, using its
fixed language/recipe; see [live scheduling](classroom_summaries.md#opt-in-processing-during-capture). An interrupted
capture is supported but remains visibly interrupted after recognition. No missing
microphone audio or classroom time is invented.

## API and storage

Routes below are under `/api/v1/captures/{capture_id}`:

| Route | Behavior |
| --- | --- |
| `GET /transcripts?language=en` | At most 240 lightweight completed descriptors; sequence, source hash and stored-result hash, without transcript text. |
| `POST /chunks/{sequence}/transcript` | JSON `{ "language": "en" }` (`en`, `zh`, `auto`); return cached evidence or recognize the exact stored WAV and commit it. |
| `GET /chunks/{sequence}/transcript?language=en` | Read one committed result; 404 when the language/chunk has no saved result; available without loading a model. |

A `ChunkTranscript` includes capture ID, zero-based sequence, requested language,
start/sample count, commit time, result SHA-256 and the unmodified raw ASR result.
The source filename is deterministic: `classroom-{UUID}-{sequence:03}.wav`. Before
writing/reading, validate its exact filename, byte size, SHA-256, PCM duration and
language; course binding must be absent. Preserve `raw_text`, raw local timestamps,
engine/model provenance and any timestamp-recovery rejected evidence.

`capture_transcripts` shares the private session database and references the composite
capture/chunk key with cascaded deletion. The key is `(capture_id, sequence,
requested_language)`. A first valid committed result wins; later valid provider variants
cannot overwrite it. Changing the configured model does not silently regenerate an
existing key; explicit re-decode/version history is future work. The `auto` key is
separate from the detected language. Result data is checksummed on read, individually
capped at 2 MiB, and has a global 128 MiB live-data quota based on actual BLOB lengths.
Corrupt results fail closed rather than being replaced. Deletion during inference
cannot resurrect the capture or insert orphan text.

The API uses the same single ASR capacity slot as the short recorder. Concurrent cache
misses recheck committed state inside that slot before invoking inference. No database
transaction is held during model inference. The model service retains its existing
isolated/warm process limits and application lifecycle cleanup. This is serialization
within one application process; multiple server processes may duplicate an initial
inference, while transactional first-write preservation still protects stored evidence.
Cached reads bypass model waiting. Errors and responses are private/no-store.

## Reading and timestamps

The UI loads one chunk result at a time and renders at most 50 raw segments per page.
Navigation includes chunks without text, so progress gaps are not hidden. Empty speech
results are valid completed records, not failures. Language selection changes the result
collection, not the stored raw text.

A displayed classroom timestamp is `chunk.start_sample / 16000 + segment local time`.
These are sampled-audio positions, not wall-clock lecture positions. The original local
ASR timestamps remain unchanged in stored/exported JSON. An ASR timestamp can be wrong,
and the existing one-second tolerance may extend beyond a chunk; out-of-range start
positions are not offered as seek targets. Valid seek targets load and verify that exact
chunk WAV, then seek within it. Boundary overlaps/word cuts are not deduplicated,
corrected or filled by inference. Timestamp recovery is disclosed and its rejected
original evidence remains downloadable.

Each chunk can export its raw JSON evidence and offset metadata. Whole-class export
is also available as JSON or UTF-8 TXT, for closed or interrupted recordings, without
calling a model. Cross-chunk re-decoding, stitched playback, notes and semantic merging remain pending. Source-bound classroom
English-to-Chinese translation and bilingual exports are described in
[classroom translation](classroom_translation.md).

## Whole-class export

`GET /transcripts/export?language=en&format=json` (or `txt`) reads a single database
snapshot, validates every included result, and returns a private attachment capped at
32 MiB. A corrupt result rejects the whole download; oversized output returns 413,
with per-chunk JSON still available. Open captures return 409. Concurrent newly
committed results appear in a subsequent export, never as a mixed snapshot.

JSON kind `classroom_raw_transcripts`, schema `1`, contains the full capture metadata,
requested language, sample rate/time basis, and an ordered `transcripts` array. Missing
results are `null`, explicitly listed in `missing_sequences`; `completed_count` and
`complete` describe saved text coverage only. An interrupted recording can have complete
text coverage while missing unsaved microphone audio. Each non-null entry retains
its original result, hash, source, sample offset, local timestamps and rejected timestamp
recovery evidence. This export is not a session-archive import format or an audio backup.

TXT adds explicit per-chunk sample-time headings, source-engine labels and missing/empty
markers around unchanged raw text. It does not merge, deduplicate, correct or fill word
cuts at chunk boundaries. Full provenance and recovery evidence require JSON. Neither
format contains the original audio. The browser bounds response reads, checks JSON
source/order/progress, and prevents cancelled or stale downloads from completing.

## Validation evidence

Tests use a clearly synthetic ASR provider, not a claimed accent/accuracy benchmark:
source/duration/language mismatch rejection, crash/restart cache reads, language isolation,
checksum/type/oversize corruption, quotas, first-write preservation and deletion during
inference. A concurrent API test proves duplicate requests decode once and share the
model slot with the original short recorder. JavaScript tests verify serial missing-only
scheduling, stale cancelled replies and strict raw/source/sequence validation.

Chromium runs real storage/API/UI flows with a test-only synthetic provider: queue,
refresh without re-decode, failure/retry, cancellation with a committed late reply,
interrupted recordings, separate language results, invalid receipts, raw JSON preservation,
50-segment pagination, absolute sample-offset display, correct per-chunk seeking,
cascaded deletion and mobile layout. The provider host is under `tests/`, not part of
the shipped application. Real ASR accuracy, boundary word-loss rates and two-hour
real-device endurance remain unmeasured.

# Durable classroom excerpts

Closed classroom captures can now keep extractive notes for each saved ASR chunk.
The classroom page provides explicit generation/resume, per-chunk reading,
original-audio seeking and JSON/TXT downloads. It requires no translation model or generative model. The replaceable
`NotesExtractor` uses the existing `time-buckets-lexical-v1` selector, taking at most
six complete original segments from each chunk. This is selective quotation, not
an abstractive summary or a guarantee of knowledge-point coverage. Raw ASR is never
modified. Chinese is accepted, but lexical selection quality across languages and
real lecture content has not been benchmarked.

All routes below are relative to `/api/v1/captures/{capture_id}` and inherit private
`Cache-Control: no-store` handling.

| Operation | Contract |
| --- | --- |
| `GET /notes?language=en` | Ordered per-chunk progress: `missing_transcript`, `pending`, or `completed`, with source/result digests. |
| `POST /chunks/{sequence}/notes` | Body: `{"language":"en","source_transcript_sha256":"<digest from progress>"}`. Extract and save one chunk. |
| `GET /chunks/{sequence}/notes?language=en` | Read the immutable saved result; missing result returns 404. |
| `GET /notes/export?language=en&format=json` | Snapshot export with full original transcripts, saved notes, projected classroom timestamps and explicit missing/pending entries. |
| `GET /notes/export?language=en&format=txt` | Human-readable excerpts, missing states, omitted counts and timeline warnings. |

A client can resume by fetching progress and posting only `pending` entries in
sequence. An empty ASR result is still processed: a completed result with no
highlights and `no_speech` warning differs from missing ASR. `en`, `zh` and `auto`
are separate source collections. A stale source digest returns 409, including on a
cached retry. No endpoint silently invokes ASR or translates the source.

Each record binds capture ID, sequence, language collection and immutable ASR
result hash. A stable request UUID also binds the fixed six-excerpt profile.
Storage reads check the bounded JSON checksum and independently validate exact
source text, segment indices, local timestamps, coverage counts and warnings.
Extractor input is copied so a faulty implementation cannot mutate the reference
used for validation. Course evidence is not accepted by this profile.

Writes use `BEGIN IMMEDIATE` and first-write-wins semantics. Duplicate concurrent
requests may compute twice but return the same committed result. There is no
transaction held while extracting. A concurrent deletion prevents the result from
being recreated; deleting a capture cascades through its excerpt rows. Limits are
512 KiB per notes result and 64 MiB total stored notes. Export uses one read snapshot
and the shared 32 MiB output bound; exceeding it returns 413 without a partial file.
Read individual chunks when the whole-class export is too large.

JSON `classroom_highlights` use `start_sample / 16000 + local_seconds`; nested notes
retain original chunk-local timestamps. These positions describe saved audio,
not wall-clock classroom time. ASR timestamps remain unverified; recovery warnings
remain attached. Interrupted recordings may lack unsaved sound. TXT is for review;
JSON preserves original transcripts and full provenance, while audio is downloaded
separately. Neither export is an archive-import format.

Deterministic tests cover restart/resume, language isolation, empty results,
source pinning, semantic and byte corruption, faulty extractors, quotas, concurrent
writes/deletion, sample offsets, private API errors and bounded exports. Synthetic
fixtures establish contract behavior, not real lecture summary quality.


## Classroom page

After finishing or recovering a classroom capture, generate its raw text, then choose
**生成／继续整堂课摘录**. The serial queue reloads progress and processes only pending
chunks for the selected ASR language collection. It never starts ASR or translation.
Empty recognition can have a completed empty excerpt result; missing transcription
stays explicitly missing. No model installation is needed for this selector.

Open a saved chunk to inspect up to six verbatim highlights, omitted counts, full
original text and time-recovery warnings. Playback uses the verified chunk and local
ASR timestamp; displayed classroom time adds the saved sample offset. Results are
inserted as plain text, including any markup present in the transcript.

The browser independently checks source bindings, the fixed-profile UUIDv5 request
identity, original text hash, indices, timestamps, coverage and warnings before
showing results. JSON exports also validate each chunk and projected classroom time.
Single-chunk JSON provides a fallback if the bounded whole-class export is too large.
These files preserve evidence but are not archive-import files.

Cancel stops waiting and subsequent chunks; the in-flight server result may still be
saved. Refresh progress before continuing. Switching captures/languages or leaving
the page invalidates old results. While the excerpt queue/read/export is busy, the
page disables conflicting recording, deletion, language, ASR and translation actions.
Cancellation does not delete existing results.

Tests use synthetic ASR with real excerpt selection and SQLite persistence. They
exercise backend/browser evidence parity (including Python Unicode whitespace),
tampered source/text/timeline rejection, pending-only continuation, cancellation,
refresh/reopen, missing/empty collections, safe text rendering and mobile layout.
They do not establish real lecture coverage or recognition quality.

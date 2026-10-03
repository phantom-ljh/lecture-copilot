# M4K — durable per-chunk classroom translation and bilingual exports

The **整堂课中文翻译 · 保存与继续** panel explicitly starts a serial queue for the
selected ASR language collection of a closed or interrupted capture. Only detected
English, meaningful raw text within the existing 6,000 Unicode-character translation
request contract is translated to simplified Chinese. There is no correction of ASR,
no cross-chunk word merging and no classroom summarization in this milestone.

## Source identity and persistence

Translations reference the immutable `(capture_id, sequence, requested_language)` ASR
key and its stored-result SHA-256, not merely similar text. They preserve the exact
`source_text`, its UTF-8 hash, model/tokenizer provenance, translation subchunks and
numeric-review evidence separately from raw ASR. Sample offsets remain those of the
original audio; the bilingual JSON also contains original ASR local timestamps and
any rejected timestamp-recovery evidence. Numeric presence flags are advisory, never
a semantic-quality guarantee or an automatic edit.

`capture_translations` shares the private archive SQLite database, cascades from the
ASR key, and records first-write immutable results. Reads validate checksums, size,
ASR fingerprint, text identity and numeric-review reconstruction. Each result is at
most 256 KiB and live result BLOBs have a transactional 64 MiB quota. Retry returns an
existing valid result even at capacity; corrupt results fail closed. Deleting a
capture during inference cannot resurrect its audio, text or translations. Changing
a configured model does not silently regenerate a saved translation; explicit model
version histories remain future work.

## API

All routes are under `/api/v1/captures/{capture_id}` and private/no-store:

| Route | Meaning |
| --- | --- |
| `GET /translations?language=en` | One validated lightweight entry per audio chunk: state and fingerprints, without source/target text. |
| `GET /chunks/{sequence}/translation?language=en` | Read one saved result without a model; 404 if none exists. |
| `POST /chunks/{sequence}/translation` | Body `{ "language": "en", "source_transcript_sha256": "…" }`; translate exact saved raw ASR or return cached result. |
| `GET /translations/export?language=en&format=json` | One validated bilingual database snapshot, also available as UTF-8 `txt`. |

Progress distinguishes `missing_transcript`, `empty`, `unsupported_language`,
`unsupported_text`, `pending` and `completed`. Empty text does not imply silence or
intact audio. `auto` and `en` ASR collections are separate even if both detect English.
Non-English or ineligible text is preserved and labeled, not fed to the English model.
The queue processes only pending entries in source order and stops on failure. It
shares the **same** translation capacity slot with short-recording translation.
Concurrent cache misses recheck saved state inside that slot before inference.
Inference holds no database transaction. This is per-process serialization, not a
multi-process job scheduler; first-write integrity still applies across processes.

## Page ownership and recovery

Queue launch is explicit; keep the page open. Refresh reads committed results and
allows explicit continuation. Cancelling stops this page's wait and later requests;
current server inference may finish and save. Refresh progress to check. No durable
background queue or live translation during classroom recording is implied.

The selected ASR language, microphone ownership, record selection/deletion and model
queues are coordinated within this page. Source progress reads can run alongside
translation metadata reads so reopening never requires generating text again. This
does not coordinate independent tabs. Views load one chunk source/result pair,
check the exact source, then show raw text and translation using text nodes. Stale
cancelled replies cannot alter the new workspace. Saved translations remain readable
and downloadable when the model is unavailable.

## Bilingual downloads

JSON kind `classroom_bilingual_transcripts`, schema `1`, contains capture metadata,
requested ASR language, sample time basis, ordered entries with raw `transcript`,
separate `translation`, state and sequence, plus counts for all six states. The JSON
is evidence export, not the existing session-archive import format. TXT preserves
raw and translated text in separately labeled sections with explicit missing,
empty, unsupported and pending markers. JSON carries full model/source/recovery
provenance. Neither format contains audio or fills missing microphone time.

The same 32 MiB export cap as raw exports applies. Reads use one SQLite snapshot;
corruption rejects the entire export, and an oversized export returns 413. The
browser bounds response reads and validates JSON order, state counts, raw evidence
and translation-to-ASR identity before downloading. Export does not run a model.
For very large evidence collections, open each chunk pair and use **下载本段双语 JSON**
(kind `classroom_bilingual_chunk`) to back up its raw ASR and saved translation together.

## Evidence and limits

Deterministic tests use explicitly synthetic providers and are not translation-quality
or accent benchmarks. Coverage includes source mismatch, wrong expected fingerprints,
cached restart, Unicode eligibility, language isolation, quota/size/corruption,
first-write concurrency, deleted-during-inference, shared short-workflow capacity,
private error mapping, bilingual preservation and export budgets. Browser cases cover
refresh, ordered continuation, failures, cancellation with committed late responses,
missing/empty/non-English state, corrupt receipts/exports, deletion and mobile layout.

Real English-to-Chinese quality, professional-term accuracy, chunk-boundary coherence,
latency and real-device endurance still require representative classroom evaluation.

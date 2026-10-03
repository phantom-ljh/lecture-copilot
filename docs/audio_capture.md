# Microphone capture and offline scoring — M4A

## Workspace recording

The workspace exposes **开始录音**, **停止录音**, playback, audio download, recording
metadata download and **清除录音**. Recording is independent of course preparation.
If a saved course is open when capture starts, its ID/name/version/fingerprint are
snapshotted into the metadata; later edits or course switches do not relabel that
recording. Unsaved courses are not associated. The microphone is requested only
on an explicit start click. By default audio stays in the page until **生成原始文字** explicitly uploads it.
M4C **开启周期字幕** separately opts into automatic local-service uploads during
recording and complete-recording ASR after stopping; see [periodic captions](live_captions.md).

`recorder.js` is separate from course UI logic. It uses getUserMedia plus
MediaRecorder, choosing supported WebM/Opus, Ogg/Opus or MP4 audio and falling back
to the browser's default. Download extensions follow the reported MIME type.
This is encoded browser audio, not a promised 16 kHz PCM stream. Playback requires
browser codec support. With periodic captions enabled, a separate AudioWorklet
captures mono PCM for preview ASR; it does not alter the original encoded recording.

State transitions: idle/error → requesting → recording → stopping → ready.
Permission denial restores start controls; pending permission can be cancelled.
A later grant from a cancelled request immediately releases its tracks. Recordings
are finalized only on the recorder's stop event, after its final dataavailable
chunk. Stop, errors, device interruption and navigation release microphone tracks.
A stop watchdog discards an unfinalized recording after 10 seconds. Device-ended
recordings retain received data with an interruption message; oversized/failed
recordings are discarded and never exposed as successful files.

The foreground recording timer targets 5 minutes, with a hard 16 MiB data budget.
Browser background throttling can delay timers/chunks, so the time limit is not a
sample-exact duration guarantee. Metadata `elapsed_ms` is wall elapsed time until the stop request (or automatic stop event), not measured decoded audio duration. The metadata is descriptive,
not an authenticated recording or an ASR benchmark result. No sample rate/channel
claims are inferred from a compressed container.

A completed recording must be cleared before starting another, avoiding accidental
overwrite. Object URLs are revoked on clear/navigation. Refresh or navigation loses
audio that has not been downloaded or explicitly saved as a classroom attachment.
The course database itself does not save recordings; optional matching original
audio is saved with classroom archives in the separate session database. See
[durable attachments](session_archives.md#durable-original-audio-attachments--m4g). Browser
permission settings are not revoked by releasing a track.

Microphone access requires a secure context (HTTPS or local loopback). The UI adds
`media-src 'self' blob:` for playback and a Permissions-Policy allowing only the
same-origin microphone, with camera/display capture disabled. No inline script,
remote recording service or analytics is added.

## Offline ASR scoring

`python -m lecture_copilot.asr.benchmark pairs.json --output scores.json`

Input is a JSON list of 1–128 objects:

```json
[{"sample_id":"clip-001","reference":"allocation of asset cost","hypothesis":"allocation of a cost"}]
```

The command accepts prepared reference/hypothesis transcripts, not audio, and runs
no ASR engine. It returns per-sample and corpus WER/CER operation counts, reference
unit counts and error rates. Corpus rates divide total edits by total reference
units, rather than averaging sample rates. Empty references produce null sample
rates; their insertions still count in corpus totals. All-empty-reference corpora
have null rates. Error rates may exceed 1 for insertion-heavy hypotheses.

Normalization is fixed/versioned: NFKC, case folding, punctuation and symbols to
spaces, whitespace collapse. WER uses whitespace-delimited tokens; CER uses Unicode
code points after removing spaces. Apostrophes/hyphens split tokens. Chinese text
without spaces is a single WER token; CER is more useful for that input. Case,
punctuation and math/currency symbols are ignored by this policy. These results
must not be compared with benchmark results using a different normalization policy.
Original transcripts are never modified or exported by the scorer.

Levenshtein scoring uses linear-memory rows, with equal-cost ties preferring
substitution/match, then deletion, then insertion. Limits: 4 MiB input file,
20,000 characters per input transcript, 2,000 normalized units per metric per
transcript, unique nonempty sample IDs, and 4 million word/character pair comparisons
per batch. Split long transcripts/batches when these budgets are exceeded.

## Verification and next work

Chromium uses a synthetic microphone for real encoding/download/decoding tests;
no personal audio is captured. Tests verify course-version snapshots, permission
failure, cancelled late grants, released tracks, duration/byte limits, device
interruption and recorder errors. Metric tests cover edit operations, normalization,
empty references, insertion rates above one, corpus weighting, limits and CLI output.

No accent/engine quality claim is supported by these synthetic tests. M4B/M4C now
provide a replaceable ASR adapter, decode/resampling, raw transcript output and
periodic previews. Latency measurement and consenting/public Indian-English
benchmarks remain pending.

API references: [MediaRecorder stop event](https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder/stop_event),
[final dataavailable chunks](https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder/dataavailable_event).

M4B connects batch transcription separately; see [the transcription contract](transcription_contract.md).

## Separate classroom recorder

The five-minute limits above apply to the original transcription recorder. M4H adds
a separate automatically saved PCM classroom recorder; see [its capture and recovery
contract](classroom_capture.md). It currently supplies audio segments, not transcripts.

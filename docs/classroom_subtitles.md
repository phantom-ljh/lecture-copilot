# Classroom original subtitle export

The classroom original-transcript panel exports SRT and WebVTT from the existing
private raw JSON export. It performs the same capture, language, chunk-order,
audio-source, raw-text and missing-coverage checks before converting any cue.
It never invokes ASR, translation or summarization. Each export reads one backend
SQLite snapshot; the paired source JSON button downloads the retained snapshot
and both generated formats without another request.

Times use saved sample offsets, not wall clock time. Files align to the complete
saved audio chunks concatenated in sequence at 16 kHz. They do not align directly
to an individual chunk or to an external recording with gaps. The app can now generate and continuously play a concatenated whole-class WAV
from verified original chunks. Subtitles remain separate downloads and are not
automatically attached to the audio player. Interrupted audio can have unsaved speech, even when all
saved chunks have transcripts. Captions do not imply verified ASR alignment.

Each segment remains a separate cue, preserving overlaps and chunk boundaries.
Display text replaces ASCII control characters with spaces, collapses whitespace
and escapes ampersands and angle brackets. Full original whitespace and recovery
evidence remain in the source snapshot. SRT player entity/overlap behavior varies;
WebVTT has a [defined text syntax](https://www.w3.org/TR/webvtt1/#webvtt-cue-text).
No claim is made about every external player's SRT rendering.

Start times round down and end times round up to milliseconds, then clamp to
`ceil(chunk start ms)` and `floor(chunk end ms)` to stay within saved audio.
A zero-duration cue becomes one millisecond only when that interval fits. Blank
text and times outside a representable audio interval are omitted with explicit
reasons. The audit references original sequence/segment indices, cue number,
final times and whether native timing changed. Missing transcript chunks and
transcripts with no segments are separate coverage states. Nothing invents
spoken text for gaps. Empty SRT and header-only WebVTT are valid export outcomes.

Read transport remains bounded at 32 MiB with cancellation and a 60-second UI
wait limit. Conversion allows at most 20,000 source segments, 8 MiB combined
caption text and 64 MiB source bundle; exceeding a limit fails the whole export.
Download individual source JSON chunks instead. The source bundle is replaced on
new subtitle requests and cleared on capture/language/result-view invalidation,
reload or page exit. Cancelled/stale replies cannot download or update it.

Tests cover deterministic cue/source contracts, timing/encoding/budgets, actual
backend JSON compatibility, persisted browser downloads and browser WebVTT parsing.
Synthetic ASR fixtures do not measure real alignment, accuracy or model latency.

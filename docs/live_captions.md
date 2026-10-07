# Periodic rolling-window captions — M4E

## User flow

Configure the local ASR model as described in [the transcription contract](transcription_contract.md).
Before recording, select a language and explicitly enable **开启周期字幕**. This
opts into automatic same-origin audio uploads during recording and a full-recording
transcription after stopping. The default remains local recording with manual upload.
The language and opt-in controls are locked during capture; a completed recording
must be cleared before starting another. A saved course is snapshotted once at start.

**暂定字幕** shows only the latest window of at most 12 seconds, replacing the
previous preview in full. Earlier original window results remain in download history. It does not append or stitch overlapping ASR segments, guess missing words,
or apply course terms. The **原始转录** panel appears only after full-recording ASR
completes. Both outputs may contain recognition errors. The final result is the
complete-recording version to check against the original audio, not verified truth.

**下载字幕原始历史** exports `caption-history.json`: schema version, mode, language,
captured course, cancellation flag, and ordered revisions containing sequence,
preview/final kind, captured duration, receive time and the unchanged API result.
Current exports retain schema_version="2", mode="periodic-windowed", preview_window_seconds=12,
and preview_timebase="captured-pcm". Earlier schema-2 exports used a 30-second window; each export records its own window size. Older schema 1 files describe cumulative
previews; they are historical files and are not rewritten.

Each preview revision adds `window` with start_seconds/end_seconds and an optional
`gap_before` interval. These offsets count received 16 kHz PCM from worklet startup,
not original-recording or wall-clock time. The returned ASR segments remain local
to their input window and are never shifted or stitched. `captured_seconds` is the
window end offset; API duration measures only the window's audio. Final revisions
have window=null and gap_before=null, and their API duration/segments refer to the
complete original recording.
Each result retains raw segments/text, source/model SHA256 and corrected_text=null.
Each revision also records `service_wait_seconds`: browser wall-clock elapsed time
from request setup through decoded response, clamped to zero if the clock moves
backward. It includes service/queue/network waiting and is not native inference time.
The UI shows this measured request wait and a processing status while earlier text
remains visible. `failures` is a bounded list (at most 80) containing request kind,
window, HTTP status when available, safe reason, elapsed wait and receive timestamp.
It preserves evidence when a failed preview pauses capture; no transcript is invented.
Cancelled late responses are ignored. A preview arriving while final transcription
is pending is retained in history but never shown as the current caption.
**下载转录 JSON** continues to export only the final/manual raw API result.

## Audio and scheduling

An AudioWorklet mixes input channels to mono, clips and converts samples to signed
16-bit PCM. An AudioContext requests 16 kHz; if that exact rate or AudioWorklet is
unavailable, previews fall back to full recording transcription. PCM batches contain
4096 samples; variable browser render block sizes are supported. The processor
outputs silence, so the microphone is never echoed to speakers. The main thread
creates a complete little-endian WAV with an accurate frame count for each preview.
MediaRecorder runs separately and remains the original playback/download/final ASR
source. Unfinished compressed recording blobs are never sent as previews.

Every four seconds after worklet setup, a preview is submitted if at least four
seconds of new PCM exist and no request is active. Busy intervals are skipped, with no
pending preview backlog. A fixed 192000-sample ring retains only the newest 12
seconds. WAV snapshots copy those samples in exact chronological order, including
partial ring wraps. Buffer updates cannot mutate an in-flight WAV. When a request completes, four seconds of new audio trigger the next request immediately; an unchanged window is never resubmitted. Early previews
are shorter than 12 seconds; subsequent four-second updates ordinarily overlap
by about 8 seconds. No word deduplication or transcript alignment is inferred.

A window starting after the last accepted preview's end leaves a preview coverage
gap. That interval is recorded in gap_before and a visible notice remains for the
rest of the recording. This can occur when inference/timers are delayed enough to
skip more than a window, or when the first submission is delayed. The notice does
not mean the original audio was discarded; stopping still transcribes that file.
Overlapping or touching windows do not create a gap. All historical raw results,
including ones received while final transcription is pending, are preserved.
Only one request from a session is active. Stopping closes the PCM graph, releases
its buffers, discards pending preview opportunities, waits for an active request,
and then submits the completed original recording exactly once. Final completion
restores manual retry/clear controls. Previews are limited to 79 attempts (including failures),
reserving an 80th request for the final result. Total PCM capture is still capped
at 300 seconds, but retained PCM is at most 384000 bytes. Each WAV is at most
384044 bytes (12 seconds plus a 44-byte header); snapshot/WAV/Blob construction
can temporarily add copies of that data. Original encoded recording and raw
history have separate existing budgets. ASR output/server limits are inherited
from M4B; model reuse from M4D.

This is periodic rolling-window batch inference, not a low-latency streaming
protocol. M4D reuses the isolated model and M4E bounds preview audio independent
of accumulated recording length. Four seconds is a scheduling interval, not a
latency guarantee. Background throttling or slow inference can still delay results.
A 12-second boundary may cut a word/sentence; overlapping windows do not guarantee
consistent recognition. No accuracy improvement is claimed.

PCM begins after worklet initialization, and its unflushed tail can omit up to
4095 samples. Preview offsets are relative to this received PCM timeline, which
is not aligned to MediaRecorder timestamps. Stopping uses the complete original
recording for final ASR, including any startup/tail audio that it captured. Neither
pipeline can restore sound lost due to hardware/browser interruption. Durable
sessions, robust transcript alignment and representative latency benchmarks remain
future work.

## Failures, cancellation and privacy

An explicit HTTP 502 or 504 preview response permits up to two consecutive recovery
attempts, after four and eight seconds respectively. PCM capture and original
MediaRecorder continue. Recovery submits the latest window only when at least four
seconds of audio newer than the last **submitted** window exist; failed audio is
not resubmitted. A successful preview resets the streak; the third consecutive
failure pauses previews. The timer keeps at most one client request active and
never builds a queue. The 79-attempt budget includes failed requests. Stopping
bypasses recovery cooldown and gives final transcription priority; cancellation,
processor/context interruption and the PCM budget prevent late recovery.

Network failures, browser deadline aborts, malformed responses, HTTP 409/422/503
and other statuses do not trigger automatic recovery. The server may still be
processing after an uncertain disconnect/abort; automatic resubmission could queue
duplicate work. No unavailable model is downloaded and no invalid result becomes a
transcript. Each failure exports `recovery` (`next-fresh-window`, `final-pending` or
`paused`) and nullable `retry_after_seconds`, recording the decision at that time,
not guaranteeing a later request. Raw-history download is enabled by failed
requests even before the first successful subtitle. Final/manual retry behavior
remains unchanged. These controls improve functional recovery, not native accuracy
or measured real-time latency.


Worklet initialization failure, sample budget exhaustion, processor errors or a
permanent/ambiguous preview failure pauses previews without discarding the recording. A context
leaving running state also pauses previews and closes the PCM graph, rather than
silently joining samples across a known interruption. MediaRecorder continues
until stopped; the original recording must be listened to for missing audio. Stopping
still attempts full transcription. Final failures visibly restore manual retry;
a provisional result is never relabeled as final. Module loading and audio-context resume each have a 10-second
client timeout. Each transcription wait uses the configured server ASR timeout
plus 60 seconds; decode/queue time can consume that margin.

**停止字幕等待** stops preview capture, discards pending final work and cancels
client waiting, while microphone recording continues until explicitly stopped.
After stopping, **取消等待** also cancels the automatic final wait. Neither claims
to stop already-running server inference. Late responses cannot mutate caption
text, exports or a subsequent recording. Clear/error/navigation close the worklet
and abort waiting; existing microphone lifecycle and object URL cleanup still apply.

Audio, PCM and history remain page memory or temporary local-server files, with no
new database persistence, analytics or external audio service. Download needed
files before refreshing/navigating. The opt-in survives clearing a recording only
within this page; it is not persisted across reload. Default same-origin CSP is
preserved without unsafe-eval or inline worklet scripts.

## Verification

Deterministic DSP tests verify clipping, stereo mixing, transfer-buffer replacement,
variable render blocks and silent output. Ring tests compare 1000 differently
sized packets against an independent tail reference, covering wraparound, oversized
packets and immutable snapshots. Controlled 80-second PCM verifies exact WAV
samples/12-second bounds, overlap, coverage gaps and unchanged final audio. Chromium uses a synthetic microphone and
actual AudioWorklet/MediaRecorder for WAV headers/sample capture, serial scheduling,
final priority, immutable course binding, HTML-safe output, revision export, mobile
overflow, cancellation with an AbortSignal-ignoring provider, preview/final failures
worklet fallback/closure, rolling range/history UI and actual AudioContext suspension. UI fixture responses are test doubles, not production
ASR. The existing batch/recording tests remain required.

A local tiny.en smoke check sends FFmpeg flite synthetic speech through actual
browser PCM previews and encoded final audio, using the real API/model for both.
The M4E check waits for a preview starting after PCM offset zero, verifies every
real preview input is at most 12 seconds/960044 bytes, and verifies final ASR
receives the longer original encoded recording. This verifies the pipeline only;
it is not an accent, accuracy or latency benchmark.

A separate repeated-short-sentence synthetic loop made tiny.en emit an end timestamp
past the allowed audio-duration tolerance at approximately 24 seconds. The existing
server validation rejected that result with 502 and paused previews while preserving
original audio. This limitation is not corrected by the ring buffer; neither raw
text nor timestamps are silently adjusted. Duration-bound regression coverage is
retained, and representative real speech/engine benchmarking remains necessary.

M4F now permits one word-alignment retry for this class of duration overrun while
preserving the first rejected text/timestamps in each recovered result and its
history export. Preview/final labels disclose native re-decoding and possible word
changes. Both attempts share the worker timeout; invalid retries still fail safely.
See [recovery contract and measured synthetic evidence](transcription_contract.md#timestamp-recovery-evidence).

Browser references: [AudioWorklet processing](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorkletProcessor/process),
[AudioWorklet setup](https://developer.mozilla.org/en-US/docs/Web/API/Web_Audio_API/Using_AudioWorklet).

State reference: [AudioContext states](https://developer.mozilla.org/en-US/docs/Web/API/BaseAudioContext/state).

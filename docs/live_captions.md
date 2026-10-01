# Periodic provisional captions — M4C

## User flow

Configure the local ASR model as described in [the transcription contract](transcription_contract.md).
Before recording, select a language and explicitly enable **开启周期字幕**. This
opts into automatic same-origin audio uploads during recording and a full-recording
transcription after stopping. The default remains local recording with manual upload.
The language and opt-in controls are locked during capture; a completed recording
must be cleared before starting another. A saved course is snapshotted once at start.

**暂定字幕** shows the latest cumulative preview, replacing the previous preview in
full. It does not append or stitch overlapping ASR segments, guess missing words,
or apply course terms. The **原始转录** panel appears only after full-recording ASR
completes. Both outputs may contain recognition errors. The final result is the
complete-recording version to check against the original audio, not verified truth.

**下载字幕原始历史** exports `caption-history.json`: schema version, mode, language,
captured course, cancellation flag, and ordered revisions containing sequence,
preview/final kind, captured duration, receive time and the unchanged API result.
Each result retains raw segments/text, source/model SHA256 and corrected_text=null.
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

Every eight seconds after worklet setup, a preview is submitted if at least one
second of PCM exists and no request is active. Busy intervals are skipped, with no
pending preview backlog. Snapshots contain all PCM captured so far, rather than
relying on compressed-container continuity or uncertain transcript alignment.
Only one request from a session is active. Stopping closes the PCM graph, releases
its buffers, discards pending preview opportunities, waits for an active request,
and then submits the completed original recording exactly once. Final completion
restores manual retry/clear controls. Previews are limited to 39 accepted revisions,
reserving a 40th revision for the final result; PCM is capped at 300 seconds
(9.6 MB of sample data). A WAV snapshot temporarily requires another 9.6 MB at the
maximum. ASR output bounds and server worker limits are inherited from M4B.

This is periodic cumulative batch inference, not a low-latency streaming protocol.
M4D reuses the isolated model between requests; re-decoding prefixes still
increases work as a recording grows. Eight
seconds is a scheduling interval, not a latency guarantee; slow inference, startup,
background throttling or suspended audio contexts delay or omit previews. PCM begins
after worklet initialization, and its unflushed tail can omit up to 4095 samples.
The displayed preview duration measures received PCM, not wall recording time.
The full original recording is always used for final ASR, covering startup/tail
speech that previews may miss. A [persistent model worker](warm_worker.md) is now
available; rolling overlap/alignment,
explicit discontinuity detection and latency benchmarks remain future work.

## Failures, cancellation and privacy

Worklet initialization failure, sample budget exhaustion, processor errors or a
preview API failure pauses previews without discarding the recording. Stopping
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
variable render blocks and silent output. Chromium uses a synthetic microphone and
actual AudioWorklet/MediaRecorder for WAV headers/sample capture, serial scheduling,
final priority, immutable course binding, HTML-safe output, revision export, mobile
overflow, cancellation with an AbortSignal-ignoring provider, preview/final failures
and worklet fallback/closure. UI fixture responses are test doubles, not production
ASR. The existing batch/recording tests remain required.

A local tiny.en smoke check sends FFmpeg flite synthetic speech through actual
browser PCM previews and encoded final audio, using the real API/model for both.
This verifies the pipeline only; it is not an accent, accuracy or latency benchmark.

Browser references: [AudioWorklet processing](https://developer.mozilla.org/en-US/docs/Web/API/AudioWorkletProcessor/process),
[AudioWorklet setup](https://developer.mozilla.org/en-US/docs/Web/API/Web_Audio_API/Using_AudioWorklet).

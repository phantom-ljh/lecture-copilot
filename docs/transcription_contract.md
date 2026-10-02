# Local raw transcription — M4B

## Startup

Install `.[dev,smoke,asr]` and install FFmpeg with its executable on PATH.
Obtain a converted CTranslate2 Whisper model once, separately from audio requests:

```bash
python -c "from faster_whisper.utils import download_model; download_model('tiny.en', output_dir='storage/models/tiny.en')"
```

Set `LECTURE_COPILOT_ASR_MODEL_PATH` to that directory (prefer an absolute path),
or add it to the local ignored `.env`. Start Uvicorn from the project directory.
`tiny.en` is only an initial English smoke-test model; use a multilingual model
for Chinese. No model is automatically selected/downloaded during requests.
Model weights, `.env`, audio and transcript fixtures do not belong in Git.

The UI readiness indicator checks model files, package presence and FFmpeg. It does
not guarantee that a model loads successfully; load/decoder failures are reported
without losing the downloadable page recording.

## API

`POST /api/v1/audio/transcribe` accepts multipart `file`, `language` (`en`, `zh`,
`auto`; default `en`), optional `course_id` and `course_version` together.
Supported input containers: WAV, WebM, Ogg and M4A/MP4. Extension/header matching,
nonempty input and 16 MiB upload bounds precede decoding. Audio must decode to
more than zero and at most 300 seconds. This is a byte-read bound after multipart
parsing, not a transport-level request-body limit.

Optional course binding validates the saved version at submission and snapshots
its name/fingerprint. Stale versions return 409; an absent course returns 404.
Subsequent reviews do not relabel the in-flight transcript. No course phrase hints
or initial prompts are supplied to ASR in this milestone.

Response: source filename/size/SHA256, engine and engine version, model directory
label and model.bin SHA256, language, normalized audio duration/rate/channels,
inference seconds, timestamped segments, exact concatenated `raw_text`,
`corrected_text=null`, and optional course snapshot. Raw segment whitespace is
preserved. Segment times must be finite and ordered, with end >= start and no
end more than one second past decoded duration (model timestamp tolerance).
Empty output is valid for no detected speech and is displayed explicitly.

When an otherwise structurally valid native decode exceeds the end-time tolerance,
the adapter retries once with faster-whisper's word alignment (`word_timestamps=True`).
The selected decode still passes every existing duration/order/text check; no
timestamp is clamped. Invalid structures/ordering are not retried. An invalid or
empty retry fails with 502 rather than discarding the original detected speech.
Both decodes share the existing worker timeout and output-byte budget. Normal
decodes do not perform alignment or additional inference.

Successful recovery adds `timestamp_recovery`: the reason, selected method,
`original_segments` and exact `original_raw_text` from the rejected first decode.
The selected native decode remains in `segments`/`raw_text`; `corrected_text` remains
null. Alignment can change words, so preview/final displays disclose the retry and
ask the user to check the recording. Transcript, caption-history and bilingual
JSON exports retain this evidence. The rejected attempt is not a valid transcript
and is not independently translated. Failed requests retain the existing original
recording/manual-retry behavior; rejected worker transcripts are not persisted.

Errors: 413 upload size; 422 invalid audio/unsupported model language; 503 missing
model/package/FFmpeg; 504 decode/inference timeout; 502 worker or invalid output.
Responses request no caching. Audio and results are temporary, with no database
retention. Client cancellation stops waiting; server operations may continue to
completion or their bounded timeout. Download original audio before navigation.

## Processing and boundaries

FFmpeg receives a fixed local input path and an explicitly selected container
format. Only file/pipe protocols are allowed; playlists and remote input URLs are
not accepted. Audio-only mapping converts to mono, 16 kHz, 16-bit PCM. A 301-second
decode cap enables detecting/rejecting overlong audio instead of silently returning
a truncated transcript. Decoder timeout is 30 seconds. Native decoder work is
reaped on timeout; normal and failed calls remove temporary files.

An ASR subprocess loads the explicitly configured local model in CPU int8 mode,
with offline hub access and telemetry disabled. `ASRProvider` separates the domain
from faster-whisper. The adapter enables packaged VAD, uses beam size 5 and disables
previous-text conditioning. Unsupported requested languages are rejected rather
than silently changed. No timestamps, confidence values or corrected text are
invented. ASR output remains fallible and requires listening/checking.

Inference timeout defaults to 180 seconds; configure
`LECTURE_COPILOT_ASR_TIMEOUT_SECONDS` (10–600). A per-process capacity limiter allows
one transcription worker at a time. M4D defaults to a lazy reusable isolated model
worker; set `LECTURE_COPILOT_ASR_REUSE_WORKER=false` for one-shot workers. See
[worker lifecycle and recovery](warm_worker.md). Model-load/decode/queue time is not included in
`inference_seconds`. Output JSON is bounded at 2 MiB, 5000 segments and 200000 raw
characters. Parent validation checks source identity/duration and transcript
consistency. This remains a local single-user service without account isolation.

## Verification

Deterministic CI tests cover all input containers with actual FFmpeg conversion,
stereo/rate normalization, malformed/overlong audio, missing decoder, timeout,
worker cleanup/invalid output, raw-text/timestamp validation, HTTP failure codes,
course version binding and a provider contract double. Chromium verifies encoded
recording upload, raw HTML-safe output/export, language invalidation, recoverable
failure and late-response cancellation. UI contract tests use explicit response
doubles, not fabricated production transcripts.

An opt-in real-model smoke test uses FFmpeg's flite synthetic English voice:

```bash
LECTURE_COPILOT_ASR_SMOKE_MODEL=storage/models/tiny.en python -m pytest tests/test_transcription.py -q
```

The actual tiny.en model also passed a local API and browser recording/upload
check. On one synthetic sentence, reference `asset cost` became `asset costs`:
1 substitution across 6 normalized words (WER 1/6). This is a pipeline smoke result,
not an accent or general accuracy benchmark. No personal audio was recorded.

M4C adds optional [periodic provisional captions](live_captions.md) using this API.

Next: low-latency streaming, durable transcript sessions, course-grounded
correction with separate raw/corrected fields, translation and broader benchmarks.

Adapter reference: [official faster-whisper implementation](https://github.com/SYSTRAN/faster-whisper/blob/master/faster_whisper/transcribe.py).

## Timestamp recovery evidence

The 2026-10-02 local probe used faster-whisper 1.2.1, CTranslate2 4.8.2 and CPU
int8 tiny.en. An 8-second loop of FFmpeg flite's synthetic sentence
“Depreciation means allocation of asset cost.” reproduced a duration overrun.
The [saved adapter outputs](../benchmarks/asr_timestamp_recovery_smoke.json) include
two accepted initial decodes followed by a rejected 9.98-second end timestamp and
the selected alignment decode ending at 7.90 seconds. Native words and timestamps
varied across repeated runs; the fixture does not guarantee a retry on every run.

Deterministic provider doubles verify one retry only, exact rejected-attempt
retention, detected-language reuse, unchanged tolerance, malformed/order rejection,
failed/empty retry rejection and audit validation. The opt-in repeated-speech native
test checks valid nonempty outputs through both isolated and warm services, without
assuming identical native decodes. Chromium verifies the disclosure and unchanged
recovery evidence in JSON export. Synthetic probes establish pipeline behavior,
not accuracy, accent superiority or that all short-recording failures are fixed.
The earlier short continuous-speech browser failure is not yet reproduced exactly;
16–19-second continuous WebM cuts passed in this investigation.

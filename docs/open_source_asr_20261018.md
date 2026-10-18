# Open-source ASR review and an experimental incremental server backend

## Decision

The main opportunity is architectural: the current Whisper preview repeatedly
recognizes growing/rolling windows. A transport delta saves upload bytes but does
not make an offline encoder incremental. This change adds a separate, explicitly
experimental CPU online-Transducer backend with state across packets. Formal
Whisper ASR, translation, course hints, capture storage and the classroom UI keep
their existing behavior. This is not a model replacement or a new accuracy claim.

Reviewed primary repositories, source implementations, published model cards and
licenses on 2026-10-18. Twelve projects/model families were considered; this is a
targeted broad review, not a claim to have inspected every repository online.

| Primary project | Useful feature | License/runtime finding and decision |
| --- | --- | --- |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Existing CPU int8 inference, VAD, word alignment | MIT code; retain current formal engine. Do not invent cross-window encoder-cache reuse for an offline bidirectional model. |
| [Whisper-Streaming](https://github.com/ufal/whisper_streaming) | LocalAgreement, pending hypotheses, bounded buffer trimming | MIT. Existing conservative agreement remains; borrow the separation of provisional hypotheses and committed output, without declaring model agreement to be correctness. |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Persistent online streams, native endpoint checks, CPU ONNX | Apache-2.0. Selected first adapter through the reviewed public API, pinned to runtime **1.13.8**. No native weights acquired in this change. |
| [FunASR](https://github.com/modelscope/FunASR) | Per-stream cache and explicit final-chunk flush | MIT toolkit; weights have separate licenses. Adopt session-isolated cache/finalization concepts. An offline checkpoint does not become streaming merely by passing a cache. |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Stateful speech/noise thresholds and silence endpoints | MIT. Keep endpoint detection distinct from permanently discarding captured audio. Do not promote the previously rejected aggressive VAD policy. |
| [SimulStreaming](https://github.com/ufal/SimulStreaming) | Attention-guided emission and bounded context | Current reviewed license is MIT. Its recommended large-model configuration uses substantial GPU resources; do not make that hardware or translation stack a requirement. |
| [Moonshine](https://github.com/moonshine-ai/moonshine) | Streaming encoders and CPU-oriented voice interfaces | MIT code outside listed third-party components. Current model defaults are MIT with stated legacy non-English/non-streaming exceptions. Candidate for another adapter after artifact-level review and local tests. |
| [SenseVoice](https://github.com/QwenAudio/SenseVoice) | Multilingual recognition and acoustic event handling | MIT source; official weights use their separately linked model agreement, with attribution/naming requirements. No blanket assumption that code and weights have identical terms. Not installed here. |
| [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) | Streaming state and explicit flush, multilingual candidates | Apache-2.0 code; released ASR models have their own published cards. The reviewed streaming example uses vLLM/GPU configuration; CPU/offline availability alone does not verify a CPU streaming deployment. Retain for a matched quality/resource pilot. |
| [WhisperLiveKit](https://github.com/QuentinFuxa/WhisperLiveKit) | Multiple streaming backends behind one server interface | Apache-2.0 project with separately credited components. Borrow replaceable backend boundaries; do not vendor its entire dependency/service stack. |
| [FireRedASR2S](https://github.com/FireRedTeam/FireRedASR2S) | ASR/VAD/language/punctuation separation | Apache-2.0 source; artifact/model terms still need review. A streaming VAD does not establish that every ASR checkpoint is an incremental English recognizer. No integration in this change. |
| [Parakeet Realtime EOU](https://huggingface.co/nvidia/parakeet_realtime_eou_120m-v1) | Cache-aware recognition and end-of-utterance output | This particular model card declares the NVIDIA Open Model License. Do not infer its terms from NeMo's code license or other Parakeet models. Candidate only, with no local performance claim. |

The selected English model candidate is
[sherpa-onnx-streaming-zipformer-en-2023-06-26](https://huggingface.co/csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-26/blob/main/README.md),
whose publisher card declares Apache-2.0. Its published training provenance points
to LibriSpeech. That does **not** verify Indian English, physics/accounting terms
or NUS classroom audio. It is a compatible first CPU candidate, not a declaration
that it is the best current ASR model.

[Reviewed source/blob records](../benchmarks/online-asr/upstream-review-20261018.json)
record exact Git blob IDs, including the sherpa-onnx API at tag `v1.13.8`, source
examples and license files. These are original protocol/adapter implementations
using public APIs; no upstream implementation or model weights are vendored.
Optional upstream packages retain their distributed licenses. Published benchmark
numbers are not imported as our measurements.

## Implemented path

`asr/online.py` defines a model-independent incremental decoder protocol, an
ordered PCM packet contract, per-session state, source-chain fingerprints,
idempotent retries, bounded endpoints and worker receipt validation.

`asr/sherpa_online.py` adapts the public online Transducer API. It loads one CPU
recognizer with two threads and creates a separate native stream per session/
utterance. Only new PCM enters each step. Native readiness is drained with a
bounded iteration count. A natural endpoint closes its stream; a 20-second
source-audio budget or explicit finish flushes the pending decoder before closing
it. A source packet crossing that budget is split exactly, without losing PCM.
This bounds references to utterance caches; it is not a measured ONNX memory SLA.

Flush uses 0.66 seconds of decoder-only zero padding and calls `input_finished`.
Receipts explicitly report padding samples; they are excluded from captured
sample totals, input checksums and source intervals. Partial hypotheses replace
the previous partial hypothesis. Endpoint text can be empty and is never treated
as a nonempty speech observation by the benchmark.

`asr/online_service.py` hosts the model and sessions in a warm **spawned process**.
Native jobs have a 15-second default deadline and a capped pipe message size.
Audio and JSON receipts use one fixed 97,536-byte shared-memory segment; only
short commands/acknowledgements cross the pipe. This prevents a large PCM write
from blocking ahead of the response deadline when a worker never reads input.
The segment is closed/unlinked after the worker is reaped, including failure
paths. It is not a raw recording or transcript file.
Timeout, corrupt output or worker failure kills/reaps the process and loses its
ephemeral sessions explicitly. Nonzero prefixes cannot silently resume in a new
decoder. No transcript session, raw audio file, course document or archive is
written by this path. The existing durable recorder remains the recovery source.

There is one admitted model job, at most four cached sessions, and no native job
queue. Each session retains one last receipt for exact retry. A 30-second idle
TTL is swept by the worker at one-second intervals even without new packets;
expired decoder references and cached hypotheses are released. Existing formal
ASR/MT priority is checked before online admission. Priority is not preemption,
and the native CPU impact of overlapping old/new services has not been measured.

## Configuration and assets

Disabled by default. This does not switch the browser's microphone or subtitle
transport. The API and operator benchmark are the evaluation entry points until
the engine passes native quality and end-to-end transport checks.

Server-only optional dependency:

```sh
pip install '.[online-asr]'
```

The extra pins `sherpa-onnx==1.13.8`; NumPy is optional with that extra, not loaded
by the protocol core. No Torch, CUDA, paid API, account, GPU purchase or end-user
model installation is added. No model resolution, network download or remote
Python code execution happens during recognition.

Operators must supply a reviewed, self-contained local ONNX bundle and a JSON
manifest. The loader hashes every declared asset, requires a distinct flat local
regular file for each role, rejects path traversal/symlinks/unknown fields, caps
the manifest at 16 KiB and the declared asset bundle at 1 GiB. These are asset-size
checks, not a bound on native runtime memory. External-data ONNX bundles are not
reviewed/supported by this contract; use the approved self-contained artifacts.
License labels in an operator manifest do not automatically establish legal
permissions; preserve and review the actual model's license/card.

Manifest fields:

- `schema_version`: `online-transducer-v1`; `language`: `en`.
- `model_id`, a public source URL containing a pinned 40-hex model revision,
  that revision, and reviewed `license_id` (`Apache-2.0` or `MIT`).
- `files`: exactly `encoder`, `decoder`, `joiner`, `tokens`, `license`. Each has
  `name` and its real SHA-256. No placeholder hashes or copied hashes from a
  different artifact should be accepted as model acquisition evidence.

Pin the manifest separately in server configuration, then restart:

```sh
export LECTURE_COPILOT_ONLINE_ASR_MANIFEST_PATH=/srv/online/manifest.json
# Set the actual independently reviewed manifest SHA-256, not a model-card label.
export LECTURE_COPILOT_ONLINE_ASR_MANIFEST_SHA256="$ONLINE_MANIFEST_SHA256"
```

Both settings must be supplied together. Roll back by unsetting both and
restarting. Existing Whisper model/preview settings keep their original meaning.
No new classroom UI control or automatic model/default promotion is introduced.

## Experimental HTTP contract

`POST /api/v1/audio/online` uses the existing private route and network-workspace
middleware. It accepts `Content-Type: audio/pcm` and the exact header
`X-Audio-Format: s16le-16000-mono`. It does not guess sampling rate or reinterpret
floating-point audio. Bodies are at most 32,000 bytes, read under a five-second
budget. Normal packets contain 100–1,000 ms of audio; the final packet may be
shorter or empty. Packet cadence is **not** recognition latency.

Query fields are `session` (UUID), zero-based `sequence`, `start_sample`,
`previous_chain_sha256` (zero hash for the first packet), and optional `finish`.
Samples are relative to this online session, not an existing capture's timeline.
Clients send serially, retaining an unacknowledged packet. The next packet must
start at the accepted sample position and acknowledge the returned chain hash.
Only an identical retry of the last packet returns the cached receipt, with
`replayed=true` and `native_work_seconds=null`; it does not refeed the decoder.

The chain domain-separates the protocol and binds the UUID, manifest digest,
previous chain, sequence, sample position/count, finish bit and exact PCM hash.
It is an ordered input-chain fingerprint, not the SHA-256 of a full WAV file.
The parent independently validates worker receipts and discards a worker whose
reply does not bind to the submitted packet/model.

`partial_text` is provisional. `endpoints` contain raw recognizer text and coarse
input-packet/budget source intervals, with explicit reasons and decoder-padding
counts. These are not native word timestamps or saved/corrected captions. All
responses use `scope=experimental-online-asr-v1` and `stable=false`, including a
closed stream. They must not be parsed as the existing `PreviewResult` contract.

Busy admission returns 429 without advancing the stream. Gaps, changed retries,
stale acknowledgements or expired prefixes return 409. Encoding/size violations
return 415/413/422; unavailable models/runtime, native failure and timeout return
503/502/504 with safe labels. After worker loss/expiry, explicitly restart from
zero, preferably with a fresh UUID. There is no silent fallback or automatic
conversion into saved subtitles, Chinese translation, summaries or course hints.

## Executed validation

The [stdlib validation report](../benchmarks/online-asr/stdlib-validation-20261018.json)
contains source hashes: **41 passed, 7 explicitly skipped, zero failures/errors**
(48 tests). New tests execute protocol
state, exact PCM accounting, cache isolation, mutated retries, wrong acknowledgments,
idle expiry, final flush, budget boundaries, manifest/asset validation, real NumPy
normalization, and real spawned-process timeout/crash/reaping. Native recognizers
and model assets are synthetic substitutes in these tests.
Shared-memory tests also cover a worker that never reads its maximum-size input,
a correctly acknowledged but source-forged payload, and segment removal on close.

The [logical-hour report](../benchmarks/online-asr/logical-hour-20261018.json)
feeds 36,000 100-ms packets plus 360 exact retries into a synthetic counter decoder.
All 57,600,000 logical source samples are accepted once, with 180 bounded decoder
lifetimes and no remaining live decoder after finish. This is accelerated protocol
accounting, **not one elapsed hour of speech translation**. Its Python-only
tracemalloc statistic excludes all native model memory. It is not an ASR, accent,
translation quality or latency benchmark.

Reproduce these checks without the full web/native dependency stack:

```sh
PYTHONPATH=src python -m tools.test_online_protocol --output /path/to/new-validation.json
PYTHONPATH=src python -m tools.benchmark_online_control --seconds 3600 \
  --output /path/to/new-logical-hour.json
```

The full previous pytest suite and new HTTP/lifespan integration tests remain
blocked by the incomplete FastAPI/httpx/pydantic-settings/pytest environment.
Those integration cases are explicit skips, not passed tests. The new native
runtime and candidate weights are not installed/acquired, so there is no new MIT
video WER or real native latency result. The earlier 9.79% figure remains earlier
formal-Whisper evidence, not a new result for this backend.

[Standalone Node regression](../benchmarks/online-asr/node-regression-20261018.json):
22 harnesses pass initially; one existing live-pipeline harness times out at
case 31 in the parallel run, then passes all 40 checks in an isolated rerun.
The timeout's cause is not established and the existing frontend code was not
modified. This is recorded rather than presenting the first run as fully green.
Five integration harnesses requiring Python-produced fixtures/server are excluded.
[Evidence integrity](../benchmarks/online-asr/integrity-20261018.json) binds the
reports and source snapshots. Syntax and whitespace checks pass; this is not a
complete web/native release validation.

## Native acceptance entry point

The new operator replay tool requires existing verified assets, refuses report
overwrite, writes no recognized text bodies, retains safe partial-failure reports
and returns a nonzero exit code on failure. It records unique source samples,
packet/request timing, first nonempty updates, endpoint counts, source hashes and
exact retry evidence. Its wall-clock and accelerated modes are mutually exclusive.

```sh
PYTHONPATH=src python -m tools.benchmark_online_asr \
  --audio /path/to/verified-hour.wav --seconds 300 \
  --manifest /srv/online/manifest.json --manifest-sha256 "$ONLINE_MANIFEST_SHA256" \
  --packet-ms 200 --wall-clock \
  --captions /path/to/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture3.json \
  --output /path/to/new-native-result.json
```

With publisher captions, it compares concatenated endpoint text against the
same bounded reference policy, while preserving the distinction between WER and
human accuracy. Source punctuation/caption boundary differences remain. The
first native request includes lazy worker/model loading. This IPC-only ASR replay
does not measure browser rendering, TLS, Chinese translation, formal/preview CPU
contention, or the full capture pipeline. It is not directly interchangeable with
the earlier five-minute bilingual HTTP measurement.

Promotion requires a fresh matched MIT run, then Indian-English/domain coverage,
the complete web regression and actual browser capture/translation transport,
and a real elapsed-hour endurance run. Neither a small packet size nor an
upstream leaderboard establishes that acceptance. No merge or deployment is part
of this milestone.

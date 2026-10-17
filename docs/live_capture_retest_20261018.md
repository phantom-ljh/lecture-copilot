# Paced MIT lecture capture retest

## Scope and reproduction

This run feeds the first 300 seconds of the previously acquired MIT 8.04 Spring
2013 Lecture 3, Allan Adams, at wall-clock speed. It exercises real uvicorn HTTP
routes, isolated Whisper-small CPU int8 inference, OPUS-MT Chinese translation,
capture uploads, source-bound archive writes, and archive reads. This is a server
loopback replay, not browser, microphone, TLS, remote transport or packet-loss
measurement. It is not a new video acquisition or new speaker/accent sample.

Each 3-second tick makes at most one provisional request with a growing then
rolling 9-second window. Busy client ticks are skipped without queuing stale
windows. HTTP 429 admission refusals are counted separately from failed requests.
Every 15 seconds a formal chunk is uploaded and submitted to a separate serial
ASR/MT worker. At most three formal jobs may remain pending; exceeding that
budget fails the run. Formal priority remains enabled. There is no fake provider,
accelerated playback, network latency injection, or concurrent pytest workload.

Preview explicitly enables the previously experimental short-English text-token
decoder and startup preloading. Beam 3/two CPU threads, native temperature
fallback and native VAD remain selected. No word agreement, incremental upload
or optional latest-window queue is exercised. Formal recognition uses its
unchanged default profile. This run does not promote either opt-in to a default
or change production recognition behavior.

```sh
.venv/bin/python -m tools.benchmark_live_capture \
  --audio /path/to/hour.wav \
  --captions /path/to/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture3.json \
  --asr-model /path/to/faster-whisper-small \
  --translation-model /path/to/opus-mt-en-zh \
  --seconds 300 --text-decode --startup-warmup \
  --output /path/to/new-report.json
```

The tool requires existing local assets, refuses report overwrite, records full
audio/model hashes, validates the caption hash and ASR weight receipts,
checks every successful response's source binding,
and reads every archived WAV back to verify byte identity. Text bodies are not
exported; receipts contain hashes, counts, timing and safe failure classifications.
Failed transcripts cannot be scored as empty successful speech.

The report distinguishes request processing from wait since the latest audio
sample, and wait since the first sample in that window. A 9-second rolling window
can have about 2 seconds of processing while its earliest speech has waited about
11 seconds. Formal 15-second collection likewise precedes formal processing.
Skipped requests have no latency observation; distributions report their sample
counts rather than treating skips as zero latency. Percentiles use nearest rank.

Publisher-caption WER compares the concatenated formal transcript with official
caption words selected by cue midpoint over the same 300 seconds. Joining chunks
removes internal cue-boundary scoring artifacts, but fixed audio chunk boundaries
can still affect recognition and the first/last caption boundary can differ.
This is a single-reference ASR metric, not a percentage of human-verified
correctness and not a Chinese translation quality score. No human reference
correction or paired baseline is used in this run.

## Provenance and constraints

Source and pinned model acquisition/license details are retained in
[lecture 3 provenance](new_lecture3_native_20261017.md). MIT OpenCourseWare material
is used for attributed noncommercial evaluation under CC BY-NC-SA 4.0, not for
training, commercial dataset redistribution or a claim of MIT endorsement. No
media, model weights or transcript/caption bodies are added to the repository.
Whisper-small is MIT licensed; the pinned OPUS-MT model is Apache-2.0.

The full canonical hour WAV and model weights are hashed before the native run;
the caption loader checks the publisher-caption hash. The replay directly reads
the WAV, so it does not re-verify video-to-WAV extraction in this run. Original
video provenance remains in the earlier acquisition report.

Five minutes of one lecture cannot verify hour endurance, Indian English,
cross-discipline accuracy, robustness to a public network, or commercial quality.
The 15-second smoke run reuses the first 15 seconds and adds no unique coverage.

## Actual results

The 300-second replay and final pending work finish in 303.784 seconds, after
2.327 seconds of server startup. All 20 formal chunks have archived English and
Chinese results. All 4,800,000 captured samples are present, and each stored WAV
matches its uploaded SHA-256. Maximum pending formal chunks is one: no growing
formal backlog occurred. There are no failed native requests.

| Measurement | Mean | P95 | Maximum |
| --- | ---: | ---: | ---: |
| Preview English request to first frame, 79 successes | 2.387 s | 2.914 s | 3.092 s |
| Preview bilingual request completion, 79 successes | 2.546 s | 3.123 s | 3.285 s |
| Gap between successful bilingual preview updates, 78 gaps | 3.820 s | 6.189 s | 8.879 s |
| Formal English request, 20 chunks | 4.253 s | 5.887 s | 6.975 s |
| Formal ASR plus Chinese translation, 20 chunks | 4.559 s | 6.165 s | 7.195 s |
| Formal bilingual wait since first sample, including 15 s collection | 19.570 s | 21.174 s | 22.205 s |

The first provisional English frame arrives 4.913 seconds after playback starts;
the first bilingual completion arrives at 4.980 seconds, including the initial
3-second collection window. Rolling-preview earliest-sample bilingual wait has
a mean of 11.435 seconds; the 2.546-second processing figure must not be presented
as whole-utterance or conversation latency.

Of 100 preview ticks, 79 complete, 14 receive HTTP 429 while formal work is busy,
and 7 skip because the preceding preview is still in flight. Those 21 ticks are
not failed formal chunks, but they are missing provisional updates and affect
perceived smoothness. The successful-update gap above includes their effect.
The current gate avoids an unbounded queue, but the 8.879-second worst update
gap does not establish smooth live conversation.

Formal publisher-caption global WER is **9.7902%**: 858 reference words,
32 substitutions, 15 deletions and 37 insertions. This is measured only on formal
ASR. It does not establish provisional ASR accuracy or Chinese semantic accuracy,
and `100% - WER` should not be called product accuracy. There is no paired run
with preview features disabled, so no accuracy or latency improvement is claimed
from this experiment. Previous 12-second warmup figures have a different scope.

The evidence identifies the next targets: reduce the gap caused by preview/formal
contention, reduce audio collection wait, and review recognition insertions and
deletions against the audio. Changing decode or VAD defaults without paired
coverage would not be justified by this result.

Complete count/hash/timing receipts, including skipped ticks:

- [300-second native report](../benchmarks/live-retests/mit-804-lecture3-paced-300s-20261018.json)
- [15-second smoke report](../benchmarks/live-retests/mit-804-lecture3-paced-smoke-20261018.json)

Environment: Linux x86-64, Python 3.12.14, CPU quota 8 cores, memory limit 8 GiB;
faster-whisper 1.2.1, CTranslate2 4.8.3, ONNX Runtime 1.31.0, SentencePiece 0.2.2,
NumPy 2.5.4, httpx 0.28.1 and uvicorn 0.54.0. Environment and arrival-gap summaries
were attached after replay, without changing native per-request measurements.
The report records the exact measurement harness SHA-256.

## Verification

Full regression after native measurement: **1,310 passed, 23 skipped, zero
failures/errors** (1,333 cases; structured JUnit, 111.23 seconds). Six new
deterministic cases cover exact audio bounds/seek, empty latency distributions,
busy versus failed preview responses, text-free failure receipts, unscorable
formal failures, and report overwrite protection. The two serializer warnings
come from existing deliberate invalid-correction fixtures. Compilation, report
count/hash consistency and whitespace checks pass. Ruff was not rerun following
its earlier environment segfault. No tests competed with native inference.

[Validation receipt](../benchmarks/live-retests/mit-804-lecture3-paced-validation-20261018.json)
includes counts and report/harness hashes. This change adds an operator benchmark,
measurements and documentation; it changes no product defaults or inference code.

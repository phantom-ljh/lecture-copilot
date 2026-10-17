# Formal inference priority for provisional previews

Formal captions and provisional previews use separate ASR/translation workers.
Their independent admission limits previously allowed a new preview to start
while formal inference was already running or queued. Separate processes still
compete for the server's CPU and memory. The browser discarding stale previews
does not itself stop native inference on the server.

The preview endpoint now checks both formal inference limiters on the event
loop immediately before preview admission, for JSON and staged responses.
An active or waiting formal ASR/translation request makes the preview return
HTTP 429. It does not acquire a preview slot, change its incremental audio base,
start a model call, write an archive, or enter an inference queue. Existing
browser behavior pauses the preview and accepts subsequent fresh windows.
Formal audio upload, saved transcripts and their source bindings are unchanged.

This is admission priority, not preemption. A preview already running when
formal work arrives can finish and overlap. Formal work can also arrive between
preview ASR and preview translation. The rule does not serialize all workers or
guarantee exclusive CPU time. It applies within one server process; production
worker counts must still respect available CPU and RAM. Sustained formal load
can suppress provisional previews; saved captions take priority.

Enabled by default within opt-in live preview. Operator rollback, then restart:

```sh
LECTURE_COPILOT_ENABLE_PREVIEW_FORMAL_PRIORITY=false
```

No new client installation, model, paid service or classroom control is needed.
ASR decoding settings and translation settings are unchanged.

## Native results

Four sequential server runs used baseline/priority/priority/baseline order,
with six overlap trials per run. Each run warmed independent formal and preview
workers first. Trial excerpt order alternated forward/reverse. Source offsets
were 915 and 2715 seconds: only 30 seconds of unique formal audio and two unique
overlapping nine-second preview inputs, not 24 independent utterances.

| Measure | Previous admission | Formal priority |
| --- | --- | --- |
| Warm formal ASR requests | 12 | 12 |
| Formal request mean | 3.35s | 3.15s |
| Formal request maximum | 3.70s | 3.43s |
| Repetition means | 3.33s / 3.36s | 3.22s / 3.08s |
| Overlapping preview admitted | 12/12 | 0/12 |
| Preview recovery after formal work | 2/2 | 2/2 |

The observed formal mean reduction was about 5.9%. These are request-to-result
times for fifteen-second English ASR inputs, excluding audio collection; they
are not bilingual capture-to-display delay. Maximum is reported directly,
without inferring a reliable production tail percentile from twelve samples.
Native inference accounts for most of the measured time (means 3.338/3.141s).

All twelve paired formal input/text hashes match. This establishes no observed
raw-text change for these two inputs, not improved recognition accuracy. All
four recovery requests completed English and Chinese preview stages; no archive
was created by this probe. Rejected preview requests do not count as fast ASR
or translation results. The tradeoff is fewer provisional updates during formal
work, rather than a faster model decoder.

Raw numerical receipts are the six `mit-804-lecture2-contention-*-20261017.json`
files in `benchmarks/public-caption-sources/` (four runs, summary, environment).
Models and media were reacquired with exact pinned size/hash checks. The hour
WAV has 57,600,000 mono 16kHz samples; its current container/file hash is recorded
in the environment receipt and differs from previous WAV artifacts. No byte-for-
byte reproduction of those earlier container files is claimed.

## Validation and reproduction

Fourteen deterministic checks cover JSON/staged preview during formal recorder
ASR, saved classroom ASR and formal translation, with priority on/off; no preview
model invocation under priority; slot release; saved raw transcript preservation;
automatic recovery; queued formal work; default and rollback configuration.
These fixtures are explicitly synthetic and are not accuracy evidence.

Full regression after the native runs: 1227 passed, 23 skipped, including the
existing 71-case JavaScript preview protocol harness. Two serializer warnings
come from deliberate invalid-correction fixtures. Python compilation, benchmark
CLI help and staged whitespace checks pass. No actual browser run is claimed.

The operator-only native benchmark uses the same pinned public MIT lecture and
models recorded in `benchmarks/public-caption-sources/mit-804-lecture2-acquisition.json`.
Source terms and provenance remain in `public_native_retest_20261017.md`.
Audio and models are not added to the repository or used for training.

```sh
PYTHONPATH=src .venv/bin/python tools/benchmark_preview_contention.py \
  --source-id mit-804-s13-lecture2 \
  --audio /path/to/hour.wav \
  --asr-model /path/to/faster-whisper-small \
  --translation-model /path/to/opus-mt-en-zh \
  --output /path/to/new-report.json --priority
```

Omit `--priority` for comparison. The tool starts an isolated loopback server,
warms both ASR processes and preview translation, sends a fifteen-second formal
recording, then sends one rolling nine-second preview after 250ms. It verifies
native source binding, expected preview status and recovery. Reports contain
timings and text hashes, without storing recognized text. It does not simulate
microphone capture, browser rendering, production HTTPS or continuous one-hour
operation. Repeated excerpts do not establish accent/general accuracy or Chinese
translation quality. Timing differences on a shared host remain descriptive.

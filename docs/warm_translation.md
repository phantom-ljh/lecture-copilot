# Reusable isolated local translation

The API application owns one lazy `WarmTranslationService` by default. Manual
translation, periodic captions and durable classroom chunks share the same service
and capacity limiter. The first valid request loads Marian/SentencePiece weights
and hashes; subsequent requests keep that provider instead of starting and loading
a model each time. This removes repeated initialization work; it does not establish
a measured native speedup or translation/lecture quality. No new dependencies,
model weights or paid services are introduced.

`LECTURE_COPILOT_TRANSLATION_REUSE_WORKER=false` retains the one-shot service.
Settings are snapshotted at server startup; restart after model/configuration changes.
Each API server process has its own worker and memory use. Model weights stay
resident until shutdown or failure, trading idle memory for reduced initialization.

The implementation follows the existing [ASR worker lifecycle](warm_worker.md):
explicit multiprocessing spawn, a service transaction lock, a bounded private pipe
(2048-byte directory/UUID request, 64-byte matching acknowledgement), per-job
temporary input/output files and existing exact-source/hash/chunk validation with
a 256 KiB output limit. Text is not sent over a network and offline/telemetry
settings remain enforced in the child. Provider diagnostics are suppressed.
Only the provider survives between jobs; native buffers can remain allocated.
This is not a promise of secure memory erasure.

Timeout covers startup/model loading/inference after process creation, excluding
API/service-lock queue wait. Timeout, crash, mismatched/oversized acknowledgement,
provider failure, malformed/oversized output and source mismatch retire the worker
before request temporary files are removed. The failed job is not retried. A new
request may start a fresh worker. Graceful shutdown closes the pipe and waits two
seconds; failure retirement waits 0.2 seconds, then terminates with a one-second
wait, hard-kills if needed and reaps with a five-second bound. An unreaped worker
prevents replacement. Closed services cannot restart. Both ASR and translation
cleanup are attempted even if one fails. ASGI callers without lifespan receive 503
rather than creating unowned persistent workers.

The standard suite uses real spawned children with deterministic translators,
covering load-once reuse, concurrent serialization, exact per-job source, Unicode
model directories, temporary-file cleanup, timeouts with ignored termination,
crashes, failures, invalid output/source, acknowledgement bounds, lazy/shared API
lifecycle, repeat shutdown, no replacement after failed reap and interrupt cleanup.
These fixtures establish lifecycle behavior, not native translator performance.
An optional real model check uses `LECTURE_COPILOT_TRANSLATION_SMOKE_MODEL`;
the repeated probe provides a user-facing native smoke without installing pytest.

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.runtime_probe --profile local.json --feature translation --translation-runs 3
```

The probe respects the configured reuse mode, runs the built-in synthetic source
through one owned service, reports each complete service-call duration and actual
process identity reuse, stops at the first failure, and closes the service. It
prints no generated text, model paths or private diagnostic detail. Read per-call
`service_seconds`; the component aggregate also includes cleanup. Ordinary single
probes still use the existing one-shot mode. Presence-only checks never load models.
At most five calls are allowed, exclusively with `--feature translation`. A repeated
short input is a local reuse smoke, not microphone, stream, accuracy or throughput
acceptance; compare representative speech separately.

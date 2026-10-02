# Reusable isolated ASR worker — M4D

The application now defaults to one lazy reusable ASR process per FastAPI lifespan.
The first valid transcription loads the configured local model; later preview,
final and manual requests reuse that model. Startup and UI readiness checks do
not load weights. Raw API responses, course binding, audio/output budgets and
recognition settings remain unchanged. No accuracy improvement is claimed.

Set `LECTURE_COPILOT_ASR_REUSE_WORKER=false` to retain the previous one-process-per-
request mode. Model path, timeout and reuse mode are snapshotted at application
startup. Restart the service after changing configuration or model files: warmed
weights and their fingerprint remain the original loaded version. Each API server
process owns its own worker; multiple Uvicorn processes would load multiple models.
The service remains intended for local single-user use.

## Lifecycle and isolation

`WarmTranscriptionService` uses an explicit multiprocessing **spawn** context,
keeping native inference outside the API process without forking server threads.
A service lock serializes full decode/inference/validation transactions, in addition
to the API's existing capacity limiter. Private pipe messages contain only a
server-created temporary directory and a UUID; replies contain only the matching
UUID. Messages use bounded bytes, not a network socket or pickle-based job payloads.
Requests are capped at 2048 bytes and replies at 64 bytes. Transcript JSON stays in
per-request temporary files and passes the existing 2 MiB/source/duration/raw-text
validation before returning. Every request removes its temporary audio and results.

The child caches only the ASR provider, not course state or transcript sessions.
Per-job Python objects leave scope before the next wait; model/library working
buffers may remain allocated. This is not a promise of secure memory erasure.
Weights stay resident while the server is running, trading idle memory for reduced
startup work. Offline model access, local-only decode and suppressed private
provider diagnostics are preserved.

The configured ASR timeout includes child startup/model loading and inference,
starting after process creation. Decode still has its separate 30-second timeout;
API queue wait is outside the inference timeout. A deadline kills/reaps the worker
and disposes of its pipe. Native crashes, mismatched/oversized acknowledgements,
provider failure and invalid transcript output also retire the worker. The next
request creates a fresh process. Unsupported language is a normal per-request
422 and keeps a healthy model loaded. No failed job is automatically retried.

Shutdown closes the pipe so an idle child can exit normally and release library
resources, waiting up to two seconds. Failure retirement first allows a 0.2-second
exit. If still alive, termination is followed by a one-second wait, then a hard
kill and a five-second bounded reap. If the OS still cannot reap the child, the
service refuses to spawn another worker. Shutdown marks the service closed and is
idempotent; closed services cannot restart a model. Client cancellation continues
to stop waiting rather than promising to stop server inference.

FastAPI lifespan owns service creation/closure. ASGI callers skipping lifespan get
an explicit 503, preventing an unowned persistent process. Direct
`IsolatedTranscriptionService` use remains available for one-shot jobs; direct
`WarmTranscriptionService` users must close the service in a finally block.

## Verification

Tests run actual spawned processes with a deterministic replaceable provider:
model load counts, concurrent serialization, exact per-request source/raw text,
unsupported language, native-style exit, a child ignoring termination, provider
errors, wrong source, acknowledgement identity/size, temporary file cleanup,
lazy/shared API lifecycle, repeated startup/shutdown, closed-service behavior and
the one-shot escape hatch. They also verify no replacement is created if a worker
cannot be reaped. Existing API, decode and Chromium flows remain required.

The optional real-model test performs two requests through one loaded model:

```bash
LECTURE_COPILOT_ASR_SMOKE_MODEL=storage/models/tiny.en python -m pytest tests/test_warm_transcription.py -q
```

A local FFmpeg flite English short-sentence check measured approximately 0.91 s
for the first request and 0.43 s for the second, including decode and service work.
Both used the same process/model fingerprint and preserved the observed cost/costs
recognition substitution. These are two smoke observations, not a controlled
latency benchmark or an accent/accuracy claim. A real Chromium recording check
also passed through provisional PCM and encoded final ASR with the warmed service.

M4E now bounds [preview audio](live_captions.md) to a 30-second rolling window and
marks preview coverage gaps/context interruptions. Transcript alignment, durable
sessions, representative latency/Indian-English benchmarks, and translation remain
pending.

References: [Python multiprocessing](https://docs.python.org/3/library/multiprocessing.html),
[FastAPI lifespan](https://fastapi.tiangolo.com/advanced/events/).

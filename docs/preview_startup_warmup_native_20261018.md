# Opt-in preview startup preloading and first-request measurements

## Behavior

Preview currently starts its ASR and translation models lazily on the first
request. Add the default-off operator setting
`LECTURE_COPILOT_ENABLE_PREVIEW_STARTUP_WARMUP=true` to perform that initialization
before the server reports ready. This targets the first provisional caption;
it does not alter recognition parameters or formal ASR/MT worker selection.

At startup, the preview runtime transcribes3s of synthetic zero PCM and translates
the fixed public string `Hello.` directly through its existing isolated workers.
It requires empty speech output for the zero input. Warmup does not call caption
processing, prepare a session/delta buffer, run word agreement, populate caption
or translation caches, or write a capture/course archive. Native temporary job
files follow the existing service cleanup. Normal request deadlines still apply.
Silence loads ASR/VAD but does not promise to exercise every encoder kernel.

Warmup completes before lifespan yields and health becomes ready. If it fails,
startup fails and the existing lifespan `finally` closes preview, formal MT and
formal ASR services, clearing application references. Calls are bounded by the
existing15s ASR and10s preview translation deadlines, plus normal worker cleanup.
There is no background warmup competing with a classroom request and no new
public warmup endpoint. Preview admission also prevents manual warmup from
queuing behind active caption work.

Enable on a server with the existing local models and HTTPS configuration:

```sh
export LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=true
export LECTURE_COPILOT_ENABLE_PREVIEW_STARTUP_WARMUP=true
# Restart; wait for startup/readiness before admitting classroom traffic.
```

Configuration rejects the option unless preview is enabled and server ASR
(or its preview override) and MT model paths are configured. Roll back by
unsetting the startup warmup variable and restarting. Normal startup remains lazy
by default. No classroom UI controls, paid services, dependencies, accounts,
new model weights, GPU or client-side model installation are added.
Preloading moves compute and resident-model memory earlier in the server's
lifetime, even if preview is not used. It does not reduce the3s audio collection
window or establish a faster steady-state decoder.

## Licensed inputs and actual setup

Use the existing verified MIT8.04 Spring2013 lecture3 introductory12s excerpt,
Allan Adams/MIT OpenCourseWare. Source and pinned model metadata remain in
[new lecture3 provenance](new_lecture3_native_20261017.md). This is noncommercial
MIT OCW CC BY-NC-SA4.0 evaluation with attribution, no training or media/caption
redistribution. The same video/source speaker was reused, not new accent coverage.
Whisper-small remains MIT licensed; OPUS-MT remains Apache-2.0. Existing notices
and runtime contracts are retained.

ASR/video/WAV hashes were verified in the previous VAD evaluation. Reacquired the
pinned OPUS-MT files and verified every prior byte count/SHA-256; its weight hash
is `f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9`.
The canonical source hour WAV hash is
`30b812059e9d59ee5dd5a9460f241a6fb70dccaa1d01290c0480d4b457f7f2d2`.

Actual fresh server processes, CPU int8, ASR beam3/two threads, native fallback,
native VAD, rolling-nine-second first alignment; short-text decoding and word
agreement disabled. MT beam2/two threads. Faster-whisper1.2.1, CTranslate2 4.8.3,
ONNX Runtime1.31.0, SentencePiece0.2.2, NumPy2.5.4, Python3.12.14.
Four sequential probes, order lazy1/preloaded1/preloaded2/lazy2; each uses growing
and rolling windows ending3/6/9/12/12s. Every probe starts and closes its own server
and native workers. No regression tests ran concurrently with native measurement.

## Results

| Measure | Lazy startup | Preloaded startup |
| --- | --- | --- |
| Server readiness | 0.518s | 2.208s |
| First English response | 3.392s | 1.884s |
| First bilingual response | 4.079s | 1.949s |
| Subsequent fresh bilingual requests | 2.575s | 2.635s |

First bilingual trials:4.236/3.923s lazy versus1.777/2.120s preloaded.
The mean first bilingual response falls about52.2%; server startup increases
about1.69s. Subsequent bilingual means do not improve, so this is a first-request
optimization. Launch-to-first-bilingual observed means are4.597s versus4.157s,
but that is a tiny shared-host observation, not a claim of lower total compute.

All20 speech requests complete. Corresponding input, ASR text and translated-text
hashes match across all four probes. Coverage is only12s of unique speech.
Two additional synthetic-silence ASR calls and two fixed-public-text MT calls
perform startup loading; they are not speech quality samples.

Startup timing begins before spawning uvicorn and ends at the first successful
health response, with50ms polling granularity. First response timing begins at
the HTTP preview request and includes actual local HTTP and native ASR/MT. It
excludes audio collection, browser rendering, TLS and remote network transport.
The server is ready only after the selected startup policy completes.

Subsequent means exclude the first request in both profiles and the exact final
duplicate, leaving three fresh windows per probe/six per profile. ASR reuse is
false for every measured speech request; the final duplicate can reuse MT and
is never treated as evidence of fast fresh translation. This is a small shared-
host pilot, not a confidence interval, tail-latency guarantee, commercial-quality
claim or proof of new accent/Chinese semantic accuracy. Two startup trials do not
establish long-running stability. Existing model quality limitations remain.

## Reproduction, receipts and regression

```sh
.venv/bin/python -m tools.benchmark_preview_stream \
  --audio /path/hour.wav --asr-model /path/models/faster-whisper-small \
  --translation-model /path/models/opus-mt-en-zh \
  --source-id mit-804-s13-lecture3 --beam-size 3 --alignment-first \
  --output /path/new-lazy-report.json
# Repeat with --startup-warmup and a new output path.
```

The probe pins the new environment setting in both arms, records startup readiness
separately and allows45s startup budget only for the preloaded arm. A failure is
saved and exits nonzero. `first_request` identifies the comparison sample even
when models were preloaded; `cold` is false for that preloaded first request.
Steady-state aggregation must filter `first_request`, not merely `cold`. Older
reports lack this new field. New MT-output hashes let the comparison verify
translated text without exporting it.

Numerical receipts: `mit-804-lecture3-startup-warmup-*-20261018.json`, including
four raw probes, MT acquisition, runtime/aggregate audit and regression summary.
No media, weights or spoken transcript bodies are committed.

Initial targeted checks:29passed,1skipped. Full structured JUnit:
**1327cases,1304passed,23skipped,zero failures/errors**,109.66s, including
12new cases. Two deliberate invalid-correction serializer warnings remain.
Compilation, output-hash equality, receipt SHA-256 and whitespace checks pass.
Ruff was not rerun after its earlier environment segfault. No browser test, merge
or deployment. Tests cover opt-in prerequisites, model override, canonical silence,
no cache/session mutation, hallucinated-silence rejection, busy admission, MT
failure release, before-readiness execution and cleanup after startup failure.

# Repeated network outages during a long caption session

The prior recovery policy used a shared limit of two recoveries for the whole
pipeline lifetime (since manual retry). This protected against retry loops, but
three independent short outages could stop an otherwise healthy long session.
Network recoveries also consumed the service-error recovery allowance.

## Regression reproduced and fixed

A new virtual-clock scenario appends 120 thirty-second audio metadata chunks,
representing a one-hour recording timeline. Source-bound synthetic receipts are
returned through the production JavaScript pipeline. Lost saved-POST replies are
injected at sequences 5, 25, 45, 65, 85 and 105. Each recovery is allowed 3 seconds
of virtual time, sufficient for both the 1s and 2s existing backoff policies.

Replaying against PR100's client source stops at the third independent outage,
at chunk count 46. The revised source completes all 120 chunks through all six
outages, submits each chunk once, validates the result order/sources and closes
the final recording. This is a one-hour **audio timeline**, not an actual hour
of microphone recording, model processing or continuous wall-clock endurance.

Network retries now have a separate consecutive-failure counter, still limited
to two automatic recoveries with 1s/2s delays per continuous failure episode.
That counter resets only after the full pipeline pump returns normally, with
all received progress, transcript and downstream receipts validated. A separately
reported model/service-stage failure retains its service-recovery allowance.
Successful response headers or progress alone do not reset it. A persistent
outage still stops after the initial request and two retries. Malformed/source-
mismatched receipts remain non-recoverable automatically.

The total recovery count remains available in diagnostics. Additive fields
`automatic_network_recoveries` and `consecutive_network_recoveries` distinguish
network history from the current failure streak. Service failures retain their
own prior two-recovery allowance; successful networking does not renew that
service allowance. Manual retry clears all counts as before. Cancel, manual
retry and new-chunk recovery continue to clear outstanding reconnect timers.

## Additional tests

The controlled client suite now has 21 cases. New cases cover the one-hour
timeline, repeated failure to fetch a receipt despite valid progress responses,
service recovery after multiple successful network recoveries, and manual-retry
counter/timer cleanup. The existing 40-case live pipeline and 71-case preview
protocol suites remain applicable. ASR, translation and source/correction
policies are unchanged; no recognition-accuracy gain is claimed.

The real loopback HTTP/socket probe now also streams eight sequential synthetic
caption chunks, resetting four saved-POST acknowledgement connections at
sequences 0, 2, 4 and 6. All four recover, in 1.205–1.211 seconds after detection;
there are eight POSTs, zero duplicate POSTs, and the recording closes normally.
The eight chunks represent four minutes of audio metadata; the test itself
runs faster, without model inference. These timings measure the configured
backoff and fixture transport, not real ASR latency or public Internet behavior.
The original reset/fragmented-JSON/stalled-preview scenarios also still pass.

```sh
node tests/js/classroom_network_recovery.cjs /path/to/new-controlled.json
node tools/benchmark_network_faults.cjs /path/to/new-loopback.json
```

Three numerical receipts in `benchmarks/network-jitter/repeated-outages-*`
record the old failure, the revised controlled scenario and the real loopback
probe. No models, spoken content or private recordings are included. Actual
browser rendering, one-hour endurance, Internet conditions and semantic Chinese
translation accuracy still require separate acceptance tests.

Full regression after this revision: 1229 passed, 23 skipped. Three warnings
are a framework TestClient deprecation and two deliberate invalid-correction
serializer fixtures. JavaScript syntax and staged whitespace checks passed.

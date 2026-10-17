# Audio upload recovery tested against the real storage backend

This study exercises the production capture JavaScript against a real FastAPI
server, SQLite capture repository and audio download routes. A loopback HTTP
proxy drops connections before/after storage and alters selected receipts.
It uses three distinct deterministic canonical fifteen-second PCM WAV chunks,
not speech recognition fixtures or a real microphone. No ASR/translation model
is invoked, and this is not a public Internet or browser rendering measurement.

## Findings and changes

The previous capture pump stopped recording on the first transport failure.
Losing a PUT acknowledgement after the backend stored a chunk therefore left
the browser paused with that same chunk unconfirmed in its queue. A failure
before storage also paused immediately.

Each failed chunk upload now gets at most one automatic reconciliation GET,
with a five-second timeout, only for fetch/body transport errors or timeouts.
If the exact expected chunk is already stored, acknowledge it without another
PUT. If the server still has only the confirmed prefix, send that same immutable
WAV once more. A failed reconciliation or second PUT propagates to the existing
stop/retained-buffer behavior; there is no retry loop. Ordinary requests retain
their fifteen-second timeout. The existing three-chunk backpressure stop remains
active while the network is slow, so recovery does not promise uninterrupted
capture during a prolonged outage. Audio remains in page memory until confirmed;
refreshing/leaving the page can still lose unconfirmed buffers.

The previous pump checked the newest chunk hash but did not compare prior
confirmed chunk metadata with each new receipt. A proxy could change an earlier
hash and the client would temporarily accept that receipt. Now compare sequence,
start sample, sample count, byte count and SHA-256 across the entire confirmed
prefix. Also require the current hash/count and an open capture. Invalid sources,
malformed JSON and HTTP errors do not trigger automatic retransmission. Late
results after page abandonment do not advance saved progress or acknowledge the
worklet.

## Backend/TCP results

| Injected condition | Previous client | Revised client |
| --- | --- | --- |
| PUT stored, acknowledgement lost | Stopped with chunk unconfirmed | Continued; one PUT for affected chunk |
| Connection dropped before storage | Stopped | Continued; one reconciliation and one repeat PUT |
| Persistent disconnect | Stopped, retained buffer | Stopped, retained buffer; recovery bounded |
| Earlier confirmed hash changed in receipt | Accepted receipt | Rejected, retained unconfirmed chunk |

Both successful revised cases save three chunks and close normally. Each stored
WAV is then downloaded from the actual backend, compared byte for byte with its
original input, and checked against the stored SHA-256. Both have all three
chunks intact. These are functional/integrity results, not ASR accuracy gains.

The revised probe additionally rejects a wrong current hash during reconciliation,
invalid JSON and HTTP 503, and checks abandonment during reconciliation. Across
all eight revised cases, sixteen stored chunks are downloaded and verified;
these reuse the same three unique synthetic inputs, not sixteen independent
recordings. The six failure/abandonment cases retain one unconfirmed chunk in
the capture object's page-memory queue and do not claim a confirmed completion.
The abandoned object is not a promise of persistence after the page unloads.

No request-time speedup is inferred from the short loopback fixture times.
The main improvement is continuity after a brief ambiguous upload failure and
strict receipt-source checking. Creation/close acknowledgement recovery,
actual microphone capture, browser automation, long outages and one-hour model
endurance are separate acceptance scenarios.

## Reproduction

```sh
node tools/benchmark_capture_upload.cjs /path/to/new-report.json
# Optional baseline: supply the prior client commit SHA as a second argument.
node tools/benchmark_capture_upload.cjs /path/to/new-baseline.json BASE_COMMIT_SHA
```

The script starts an isolated local backend and proxy, uses temporary private
databases, and shuts down connections/processes and removes its databases after
the study. The baseline receipt uses local commit `4210748`, whose capture client
matches PR101. Receipts in `benchmarks/network-jitter/capture-upload-*` contain
counts and statuses rather than audio or spoken content. No model/client
installation requirement or paid service is added.

Full regression: 1230 passed, 23 skipped. Three warnings are the framework
TestClient deprecation and two intentional invalid-correction serializers.
JavaScript syntax, the existing capture/worklet handoff test and staged
whitespace checks passed. No real browser or microphone run is claimed.

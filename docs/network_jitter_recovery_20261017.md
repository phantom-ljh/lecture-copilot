# Network interruption recovery and preview continuity

The lifetime network retry cap described here was subsequently replaced by a
per-continuous-outage cap; see [repeated-outage regression and fix](repeated_network_outages_20261017.md).

## Problems reproduced

The formal live pipeline previously treated a transport TypeError/timeout as a
terminal pause. Its bounded automatic recovery recognized HTTP 502/503/504,
and depended on a newly committed audio chunk. A lost response near the end of
a recording could therefore leave saved captions undisplayed until manual retry.

A staged preview already displayed validated English while waiting for Chinese,
but a stalled completion stream could occupy its single client request slot
until the 30-second total deadline. A network error also discarded the returned
English value rather than explicitly reporting a partial result.

## Changes

Classify network failures only at the fetch and response-reader boundaries.
Caller cancellation stays cancellation; invalid JSON, wrong source receipts,
validation TypeErrors, invalid response formats and HTTP 4xx do not enter the
network recovery path. A body timeout now uses the same composed deadline signal
as the fetch instead of just the caller cancellation signal.

After the current pump and any overlapping translation have settled, a network
failure schedules saved-progress reconciliation after one second, then two
seconds for a second failure. Each recovery starts with the ordinary progress
read and source validation, rather than blindly repeating the lost POST. The
existing two-recovery lifetime budget is retained and shared with committed-
chunk recovery. It is not reset by successful calls; further failures require
manual retry. New committed audio can trigger existing recovery sooner and
clears its pending timer. Cancel/manual retry also clears the timer. No online
event listeners, hidden uploads or unbounded retry loop are introduced.

After a validated English preview frame, give completion five seconds within
the existing 30-second total budget. Incoming bytes alone do not extend this
deadline. On a transport reset or timeout, retain that exact validated English
with no Chinese attached, release the client slot and allow the bounded fresh
pending window to proceed. The UI says “中文暂缓，先显示英文”. A malformed
completion remains rejected. Confirmation/cancel suppress obsolete partial
results and late translations. Incremental upload bases are cleared on failure
so recovery uses a complete source-checked window.

The rule does not interrupt a shielded native server worker. A subsequent preview
may still receive HTTP 429 until that worker finishes. The five-second deadline
can also interrupt slow Chinese computation, not just a slow connection; it is a
provisional freshness tradeoff. Before the first English frame, the existing
30-second total deadline remains. Capture upload recovery and persistent offline
storage are separate mechanisms and are not changed by this work.

## Evidence and reproduction

Seventeen controlled virtual-clock cases execute the production JavaScript
clients, including fetch/body reset, timeout, lost POST acknowledgement, end-of-
recording recovery without new audio, persistent outage bounds, cancellation,
commit/timer races, invalid receipt rejection, 50/4500ms Chinese jitter, stalled
completion, partial English and stale-result suppression. These are synthetic
receipts and protocol checks, not inference or wall-clock speed measurements.

```sh
node tests/js/classroom_network_recovery.cjs
node tools/benchmark_network_faults.cjs /path/to/new-report.json
```

The second command starts a real HTTP server on 127.0.0.1 and uses Node's actual
fetch/socket/ReadableStream behavior with synthetic speech receipts. It resets a
socket after saving a formal POST, resets after sending English, sends fragmented
JSON/UTF-8 over delayed response writes, and leaves one completion stream open.
The server and all connections are closed afterward. Recorded observations:

| Fault | Observed result |
| --- | --- |
| Saved formal POST acknowledgement lost | Recovered in 1.214s after detection; one POST, two progress reads |
| Preview connection reset after English | English retained; next window completed in 0.105s |
| Completion connection stalls after English | Client slot released after 5.006s; English retained; next window completed |

The 0.105s result is fixture/transport time, with no model computation. The old
30-second total budget versus the new five-second completion budget is a policy
comparison, not a paired 30-second wall-clock benchmark. Receipts are stored in
`benchmarks/network-jitter/`; raw spoken text, models and private recordings are
not included. These checks do not measure public Internet behavior, real browser
rendering, MIT recognition, semantic translation accuracy or commercial latency.
ASR decoding and transcript correction policies remain unchanged.

Full regression: 1229 passed, 23 skipped, including the existing 40 live-pipeline
and 71 preview-protocol JavaScript cases, 17 new controlled network checks and
the real loopback socket-fault regression. Two serializer warnings originate
from deliberate invalid-correction fixtures. JavaScript syntax and staged
whitespace checks passed. No real browser run is claimed.

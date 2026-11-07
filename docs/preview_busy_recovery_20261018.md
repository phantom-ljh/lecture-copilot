# Bounded preview recovery after formal work

The previous five-minute native run completed all formal chunks but skipped
14 preview ticks with HTTP 429 and seven while the probe client was busy.
The production browser already keeps one newest pending window; the Python
probe skipped busy ticks instead. Its 79/100 preview count therefore must not
be presented as an exact measurement of the current browser's queue behavior.
This change tests the actual browser client, including its existing latest-only
queue, and targets recovery between normal three-second audio ticks.

## Behavior and operation

Default-off operator option:

```sh
LECTURE_COPILOT_ENABLE_PREVIEW_BUSY_RECOVERY=true
```

Restart the server and reload the classroom page after changing the setting.
It is advertised only when live preview and server ASR are available. It adds no
classroom checkbox, dependency, model download, paid service or client-side model.
Disable the variable and restart/reload to roll back. Full native/browser
validation remains required before promoting this experiment to a default.

The preview route returns `Retry-After: 1` with its existing busy HTTP 429.
Only the explicitly enabled latest-only browser controller uses that hint:

- Wait one second and retry at most once, within a 2.5-second freshness budget
  measured before audio preparation. Both the hint and the boolean opt-in must
  match exactly. Old clients and default configuration continue skipping busy
  windows. No retries of network, model, validation, 500, 503 or 504 failures.
- A newer pending window immediately wakes the busy wait and replaces the old
  work. Confirmation of covered audio, recording cancellation and request timeout
  abort the wait and clear its timer/listener. Recheck freshness after canceling
  a response body as well, so a newly arrived window cannot be held by an old timer.
- Preserve exact audio/source hashes, same-origin credentials, redirect rejection,
  and incremental upload's one full-window fallback after HTTP 409. The single
  retry budget is shared with that fallback. Close unsuccessful response bodies.

There is still only one browser request plus one newest pending window, no
server inference queue, and no bypass of formal-priority admission. ASR/MT
parameters, VAD, raw/corrected transcript separation and formal archives are
unchanged. Extra HTTP attempts and extra admitted preview work can consume
bandwidth/CPU; native impact on formal work has not been remeasured here.

## Controlled comparison, not new native inference

Replay the historical five-minute native trace through the actual JavaScript
controller, with virtual time and synthetic source-bound ASR/MT replies:

```sh
node tools/benchmark_preview_recovery.cjs \
  benchmarks/live-retests/mit-804-lecture3-paced-300s-20261018.json \
  /path/to/new-controlled-report.json
```

Formal occupied intervals are fixed from the old request start/end times,
conservatively including small between-stage gaps. Known successful preview
windows use their recorded bilingual durations; other windows use the old mean.
Formal confirmations are replayed. Aborting a browser response does not free the
synthetic server slot before its scheduled work finishes. No new CPU contention,
audio collection, ASR accuracy, translation quality or public-network behavior is
measured. No optional incremental upload/word agreement is used in this trace.

| Controlled measure | Previous no-retry controller | Selected one retry | Rejected two retries |
| --- | ---: | ---: | ---: |
| Completed provisional updates / 100 input ticks | 80 | 86 | 89 |
| Mean successful update gap | 3.771 s | 3.505 s | 3.386 s |
| P95 successful update gap | 6.196 s | 5.999 s | 6.530 s |
| Maximum successful update gap | 8.888 s | 8.888 s | 9.191 s |
| HTTP attempts | 100 | 120 | 146 |

One retry improves the controlled mean gap by about 7.1% and P95 by about 3.2%,
with 20% more HTTP attempts. The worst gap does not improve. Two retries admit
more updates but worsen P95 and maximum, so that policy is not used. The tool
reproduces the rejected diagnostic by changing only the retry-count constant in
memory; it never edits production code. These are controlled scheduling results,
not claims of new measured native latency or commercial dialogue quality.

[Trace receipt](../benchmarks/preview-recovery/controlled-trace-20261018.json)
records all update arrivals, source-trace and client hashes, and the three arms.
The source is the prior attributed noncommercial MIT OCW evaluation, not a new
video or training dataset; original licenses/provenance remain in
[the native report](live_capture_retest_20261018.md). No speech/media/model weights
are redistributed here. The earlier formal WER of 9.79% remains earlier evidence;
this change does not establish a new accuracy figure.

## Executed checks and blockers

23 standalone Node harnesses pass, including the original 71 preview protocol
cases, 19 new controlled busy-recovery cases and four new actual HTTP loopback
scenarios. The latter use real Node fetch/server transport and synthetic
recognition/translation responses, not Python/FastAPI or native models. Actual
retry gaps were about 1.04/1.01 seconds; newest-window replacement took about
0.12 seconds and did not wait for the retry timer. These four functional
scenarios are not an inference performance benchmark.

JavaScript syntax, modified Python syntax and whitespace checks pass. Python
tests were added for default/explicit setting, UI prerequisite combinations,
server hint and protocol/TCP harness integration. **They and the full Python
suite were not run**: the restored dependency environment is incomplete, the
clean offline environment has no cached compatible FastAPI wheel, and public
PyPI/model configuration requests timed out through the proxy. The direct
pytest attempt reports `No module named pytest`. Prior native video/model
assets are also absent from this restored workspace.

Five existing Node integration harnesses require Python-generated fixtures or
a Python server. An initial generic invocation without their inputs failed;
they are recorded as not executed with required fixtures, not passed tests or
product failures. [Validation receipt](../benchmarks/preview-recovery/validation-20261018.json)
lists executed harnesses and explicit blockers. The old 1,310-test count is not
reused as this change's validation. No new video/model retest, actual browser,
hour endurance, deployment or accuracy improvement is claimed.

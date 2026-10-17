# Preview tail-latency diagnosis and revision — 2026-10-17

Subsequent work: [formal/preview contention and admission priority](preview_formal_priority_20261017.md).

## What the additional tests found

The native preview probe now separates client-observed first-English and bilingual
completion times from native ASR first-pass/retry work. It can select a bounded
twelve-second excerpt anywhere in a canonical hour WAV. The study used offsets
0, 915 and 2715 seconds from the already acquired MIT 8.04 lecture 2 assets.

Across 28 sequential loopback runs, the CPU comparison, alignment ablation,
baseline followup and rolling revision produced 140 two-stage requests.
There are only 36 seconds of unique audio and twelve unique overlapping input
windows; repetition is not independent speaker/course coverage. Cold starts
and identical final windows are excluded from the main warm statistics.

In the first baseline excerpt, warm request overhead outside native inference
was about 6–9 ms, while native ASR took about 1.8–2.0 seconds and translation
about 0.1 seconds. Cold startup had additional process/model initialization
and scheduling overhead. Changing HTTP transport alone would not address that
observed native-work bottleneck.

The mid/late rolling nine-second windows had native segment timestamps beyond
the accepted range. Existing bounded recovery then decoded the same input again
with word alignment. Stage diagnostics showed this second pass accounts for much
of the long tail.

## Revisions tested and selected

Four threads improved some samples but regressed others, and simultaneous formal
inference load was not tested. Two threads remain the default. Operators may
explicitly test four via LECTURE_COPILOT_PREVIEW_CPU_THREADS=4; only 2 or 4 are
accepted. Stable/formal providers continue to use two threads.

First aligning every nine-second window removed retries but made the initial
growing nine-second introduction window take 3.85/3.93 seconds instead of about
2.01 seconds. That implementation was rejected.

The selected rule applies first-pass alignment only to a rolling nine-second
preview with a positive start sample. Three/six-second previews and the first
growing nine-second window retain the prior native path. The private service
manifest carries the bounded start sample only for eligible preview jobs; the
worker checks filename, language, duration and range. No course context or prior
transcript is sent as this hint.

The final rolling rule is enabled by default within opt-in preview. To restore
the previous behavior and restart the server:

```sh
LECTURE_COPILOT_ENABLE_PREVIEW_ALIGNMENT_FIRST=false
```

Already-aligned invalid timestamps still fail validation; there is no clamping
or unbounded retry. Native text, source hashes and decode timing are retained.
This modifies provisional processing, not formal raw transcript schemas,
formal beam settings or archival correction policy. No client model or paid
service is added, and no new classroom UI controls are needed.

## Native comparison

Each profile below has eighteen warm fresh requests: three windows per excerpt,
three excerpts and two repeated trials. P95 equals the maximum at this small N.

| Profile | English mean | English P95/max | Requests over 3s | Alignment retries |
| --- | --- | --- | --- | --- |
| Baseline, 2 threads | 2.79s | 6.57s | 4/18 | 4 |
| 4-thread experiment | 2.32s | 5.51s | 4/18 | 4 |
| Rejected all-nine alignment | 2.39s | 3.93s | 4/18 | 0 |
| Selected rolling-only alignment | 2.28s | 4.00s | 2/18 | 0 |

Bilingual mean/P95 changed from 2.92/6.82 seconds to 2.42/4.27 seconds. These
are request-to-frame loopback measurements; audio collection, real HTTPS and
browser rendering are not included. There is no browser end-to-end latency claim.

For the final rolling input of the mid excerpt, English changed from
4.38/4.02 seconds to 2.12/2.06 seconds. For the late excerpt it changed from
6.57/6.47 seconds to 3.26/4.00 seconds. Ordinary windows can still get slower;
the profile is a tail/work tradeoff, not a guarantee that every request improves.
The initial growing introduction window in the corrected rule took 2.00/2.44
seconds, avoiding the rejected all-nine rule's roughly 3.9-second cost.

Each candidate has 30/30 matching raw-text hashes against its corresponding
baseline frames, including duplicates. That is twelve unique input windows,
not thirty independent utterances. These tests show no observed text change;
they do not establish semantic correctness, accent generalization or higher
recognition accuracy. Timestamp and diagnostic metadata do change.

Tests ran sequentially without overlapping pytest/model benchmarks. Profile
studies were not randomized/interleaved across all implementations, and shared
host load is uncontrolled. Three baseline followup runs reproduced the long
mid/late rolling retry, but timing differences still lack confidence intervals.
The per-stage retry counts support the specific mechanism independently of
small clock differences.

The final native aligned-word smoke also passed at offset 915 with the rolling
profile. Its exact duplicate reused ASR, and the probe correctly recorded null
current native work rather than charging the stored inference time again.
Full regression: 1213 passed, 23 skipped; the 71-case browser protocol harness
is included. No real browser run is claimed.

## Reproduction and measurement semantics

Use the pinned model/media receipts and environment from the preceding retest.
The probe explicitly sets beam, threads, word-agreement, temperature and
alignment settings so ambient server flags do not alter a comparison:

```sh
PYTHONPATH=src python tools/benchmark_preview_stream.py \
  --audio /path/hour.wav --asr-model /path/whisper-small \
  --translation-model /path/opus-en-zh --source-id mit-804-s13-lecture2 \
  --offset-seconds 915 --beam-size 3 --cpu-threads 2 \
  --output /path/new-baseline.json

# Use identical arguments, add --alignment-first, choose a new output path.
```

Run both orders repeatedly at offsets 0, 915 and 2715. For each excerpt, returned
start samples are relative to that excerpt; audio_offset_seconds and
audio_end_seconds map them back to the source WAV. Input hashes identify exact
window bytes. No caption reference is supplied to recognition.

asr_result_inference_seconds describes the result's original native work.
native_asr_work_seconds and current first-pass/retry durations are null on an
ASR cache hit; stored timing must not be counted as work performed again.
translation_result_inference_seconds can likewise describe a cached translation,
so use actual frame timestamps for current bilingual waiting time. Benchmark
reports contain hashes, counts and timings, not spoken transcript bodies.

All current raw reports are prefixed mit-804-lecture2-preview-study-. The
rejected all-nine records describe the earlier ablation before the rolling-only
private-context guard was introduced. Current --alignment-first reproduces the
selected rolling-only rule, not that rejected implementation.

Continuous-hour operation, real browser/TLS/microphone latency and human Chinese
translation quality remain unverified.

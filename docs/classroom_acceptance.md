# Local classroom acceptance

The workflow exists, but representative Indian-English accuracy, native translation/
summary quality, sustained classroom throughput and representative native Windows
installation have not passed acceptance. Core wheel startup/recovery CI covers three
operating systems. Synthetic tests do not establish real classroom results. Start by diagnosing
recognition separately; this report does not measure the complete live pipeline.

For the first real Windows CPU pilot, use [the short Chinese pilot guide](windows_pilot.md).
The explicit `runtime_probe` command checks selected production service calls; it is
separate from read-only presence checks and full classroom/quality acceptance below.

## Prepare and collect evidence

Use the [collection contract](asr_collection.md) for a corpus, audio mapping and
matching 16 kHz mono PCM16 WAV files. Use licensed public or permissioned recordings,
record source/permission notes and keep private classroom evidence local. Have a human
review reference transcripts, accent/subject labels and terminology. Synthetic evidence
must remain labelled synthetic; a metadata label does not prove consent/authenticity.

For a real pilot include Indian-English speakers, multiple subjects such as accounting
and physics, terminology, numbers, silence and difficult/noisy speech. Document sampling
and total duration; easy clips cannot represent a class. Prefer roughly 30-second clips
to match durable classroom chunks. Independent corpus clips do not establish lesson
continuity. Existing limits of 1–128 clips and 300 seconds per clip apply.

Pin model assets and record CPU, RAM, OS, power mode, threads, worker mode, prewarming
and competing applications in the hardware note. Collect separate baseline/hinted or
alternative-model runs on exactly the same sources. References never go to the provider.

```bash
python -m lecture_copilot.asr.collect corpus.json audio_files.json --audio-root samples --output-dir runs/baseline --run-id baseline --model /absolute/path/to/whisper-small --hardware-note "CPU, RAM, OS, power mode and other load; no prewarming"
python -m lecture_copilot.asr.readiness corpus.json audio_files.json runs/baseline --audio-root samples --output-dir reports/baseline
```

Use your actual paths and hardware note; the same one-line arguments work in PowerShell.
The first command explicitly runs the installed local ASR. The second verifies an
existing complete collection without new inference, weight downloads or native-engine
imports. Missing/changed/incomplete/corrupt/oversized/busy evidence fails closed.
Error exit is 2; interruption is 130, with generic diagnostics that omit private values.

Choose a dedicated report directory separate from audio, manifests and collections.
Open its `comparison.html` offline; it has escaped labels and no scripts/remote assets.
`report.json` includes accuracy, coverage, provenance and `processing_timing`.
`runs.json` includes private original speech. Reports omit transcript/reference text
but still contain potentially private labels, hardware notes and provenance.
Original receipt bytes are never changed; derived exports may be regenerated.

## Interpret timing and quality separately

| Metric | Meaning and limits |
| --- | --- |
| WER/CER and term recall | Human-reference scoring; inspect coverage/failures and accent/subject groups alongside averages |
| Provider inference time / RTF | Successful provider-reported inference, excluding decode and lazy loading |
| All-outcome service time / RTF | Collector-measured calls divided by all audio duration; includes failed/timeout calls and lazy startup inside calls |
| Service p50/p95 | Nearest-rank per-call percentiles, including all outcomes; small corpora give weak percentile evidence |
| Completed-call p95 | Successful subset only; null when no successes |
| First-sample service time | First saved call, not proof of a cold model/machine |
| Failed/timeout service time | Cost of calls without verified recognition; fast failure does not prove readiness |
| Replay queue wait / final drain | Simulation from measured calls, not observed live latency |

Replay starts at zero. In corpus order, each clip becomes available at the end of its
consecutive audio duration; one call starts at `max(arrival, previous_finish)`.
Every saved service cost is consumed, including failures, with no retries. Result
delay is `finish - arrival`; final drain is remaining time after the last arrival.
Per-sample arrivals, starts, finishes, waits and delays remain in the JSON report.
Average service RTF below 1 can coexist with spikes, failed recognition and long drain.
No automatic pass/fail, winner or readiness badge is emitted.

Model hashing, corpus preflight, service construction before the call, receipt/export
I/O, microphone/upload scheduling, translation and summary work are outside these
measurements. Replay assumes unchanged per-call costs and immediate availability;
it does not model thermal/load changes, contention or long-session endurance.
`native_readiness_verified=false` and `observed_live_capture=false` are explicit.

The [two-to-eight-run comparison](asr_comparison.md) also reports these timings.
Accuracy uses the fair completed intersection; service timing independently includes
all outcomes, including clips excluded from accuracy scoring.

## Remaining real acceptance

1. Installed-core CI covers wheel startup/data recovery on Windows/macOS/Linux.
   Install/start on a representative Windows CPU machine and verify native packages,
   actual model loading and data reopening. Presence checks do not prove compatibility.
2. Collect and human-review real permissioned Indian-English/cross-subject evidence;
   report failures and quality, then compare alternatives fairly.
3. Run extended real capture with translation and summaries enabled; measure total
   backlog, end-to-end latency, peak memory and recovery under realistic load.
4. Human-review translation terms/numbers and summary meaning/coverage. Valid source
   citations do not prove accurate or useful output.

These remain pending. Deterministic timing/scheduling tests verify reporting behavior
only and provide no new native-model accuracy or performance measurements.

# Explicit local ASR corpus collection (M5B)

The collector runs the existing isolated local faster-whisper service on a curated
English corpus, saves source-verified original results and exports the M5A run
format plus a single-run report. It neither downloads models/data nor calls a
cloud service. The production default remains local ASR; cloud translation changes
on the independent DeepSeek branch are unrelated.

## Inputs and prerequisites

Use the supported project Python 3.11–3.13, install `lecture-copilot[asr]` and
FFmpeg, and prepare a complete local CTranslate2 Whisper model directory. The
collector accepts only complete 16 kHz mono PCM16 WAV clips, at most 300 seconds
and 16 MiB each. Prepare clips before hashing them and annotating their duration;
converting audio changes the source bytes and therefore the hash. References must
be independently reviewed, not produced by the engine being tested.

Supply the M5A [corpus contract](asr_evaluation.md) and an audio mapping:

```json
{
  "schema_version": "1",
  "files": [
    {"sample_id": "clip-001", "path": "lecture-a/clip-001.wav"}
  ]
}
```

Every corpus sample must appear exactly once. Paths use forward slashes relative
to the explicit audio root. Absolute/drive paths, traversal, symlinks escaping the
root, mismatched hashes, invalid containers, incomplete PCM and duration mismatches
are rejected before any inference. Duration tolerance is one 16 kHz sample. All
sources are checked again when resumed; the active source is reread and rechecked
immediately before each call. References and successful predictions obey the
M5A 2,000-normalized-unit scoring limit.

## Run and resume

```bash
python -m lecture_copilot.asr.collect corpus.json audio-files.json --audio-root /path/to/clips --model /path/to/local-model --output-dir /path/to/new-run --run-id cpu-model-a --hardware-note "CPU description; memory; load conditions"
```

Windows accepts native paths for CLI directories, for example
`C:\Users\name\Projects\lecture-copilot\samples`; JSON mappings still use
relative forward slashes. Use an empty, dedicated output directory. The existing
service uses CPU/int8, two threads, beam size five, VAD and independent chunk
recognition. `--timeout` is 10–600 seconds for ASR (default 180); audio decoding
has the existing separate 30-second bound. Worker reuse is the default; add
`--one-shot` for a fresh isolated worker per clip. Inference calls are serial.

Repeat the exact command to continue after Ctrl+C or a crash. Committed samples
are not decoded again, including previously recorded failures/timeouts. The
in-flight sample can be rerun if its receipt did not commit. To retry a failure
or compare a different model/configuration, create a separate run directory and
run ID. This preserves the earlier evidence instead of silently replacing it.

The pinned header includes corpus/mapping fingerprints, engine version, model
weight hash, selected model-asset hashes, worker mode, timeout, hardware note and
runtime platform/Python version. Changes reject resume. Asset hashes cover
`model.bin`, `config.json`, `tokenizer.json` and present preprocessing/vocabulary
files. They are consistency fingerprints, not authenticity signatures. Do not
modify a model while collecting. Model assets are hashed locally, not copied.
An English model result must match the expected engine/version/model, source
filename/size/hash and duration, and must have no course binding or corrected text.
Rejected provider outputs become explicit `invalid_result` failures; their text
is not published as verified speech. References are never passed to the provider.

A separate SQLite write lock prevents simultaneous collectors from sharing one
output directory. It fails promptly rather than waiting indefinitely; the OS
releases the lock when a process exits. Each receipt commits transactionally to
`receipts.sqlite3`, with its own SHA-256. Resume checks the complete saved prefix,
including semantic source/model validation even if checksums were recomputed.
A missing/malformed/corrupt receipt or changed header fails closed.

## Outputs, timing and failures

On a complete run:

| Output | Contents |
| --- | --- |
| `receipts.sqlite3` | Authoritative immutable committed prefix, including raw results |
| `evidence.jsonl` | Pinned header, original validated transcripts, service-call timings and generic failure codes |
| `runs.json` | M5A original-text predictions and completed/failed/timeout outcomes |
| `report.json` | Single-run weighted scores, term retention, coverage and grouped inference timing |
| `collection-lock.sqlite3` | Collector coordination only |

Exports use temporary files and atomic replacement. Interrupted export temporary
files are cleaned under the lock on resume. Derived exports can be regenerated
from the validated receipts. Input manifests are never overwritten, including
symlinks/hard links. Foreign output files or linked output artifacts are rejected.
The JSONL and SQLite files contain private original speech; keep them local unless
sharing is intended. The report omits transcript text but contains metadata.

`inference_seconds` comes from the validated provider and excludes decoding/model
startup. `service_call_seconds` is measured around the complete service call,
including normalization and any lazy model load/rebuild plus output verification.
It also records time spent on failed calls. Corpus/file preflight, model hashing,
export and whole-run startup are outside that measurement. No wall-time aggregate
is mislabeled as inference real-time factor.

Timeouts and recoverable ASR errors commit an explicit outcome and processing
continues. Unavailable local prerequisites commit the active failure, stop later
calls and preserve the prefix. An unexpected fatal exception or interruption
stops the batch; service/worker resources are closed and only prior commits remain.
CLI failures are generic to avoid exposing private paths, provider errors or text.
Ctrl+C exits 130; other failures exit 2.

Input manifests inherit the 4 MiB bounded read. Audio reads are bounded to 16 MiB,
each receipt to 2 MiB and saved receipt blobs to 64 MiB. Selected model weights are
bounded to 4 GiB, other selected assets to 8 MiB each. Corpus size is 1–128 clips.
The M5A aggregate scoring work budget still applies: if it prevents the final
report, complete raw evidence and `runs.json` remain available for deliberate
smaller offline comparison batches. No automatic truncation or inference rewrite
is performed to make a score fit.

## What has been verified

After a complete collection, the read-only [acceptance report](classroom_acceptance.md)
can inspect one run's accuracy, complete service costs and serial replay estimate
without another model call. It reuses authoritative receipt/source verification.

Deterministic tests cover preflight, altered audio/model evidence, complete/failed/
timeout outcomes, committed-prefix resume, mutation isolation, CLI privacy,
concurrency and abrupt lock release. Integration tests exercise real FFmpeg plus
a spawned synthetic provider, worker reuse/rebuild and cleanup. These are plumbing
tests, not measured native-model accuracy, speed or accent robustness.

M5C remains pending: representative licensed public Indian-English and consented
lecture recordings, human references and measured native-model comparisons. Use
separate directories for each engine/run and the [verified collection comparison](asr_comparison.md)
command to produce combined runs and an offline HTML report from original receipts. A real benchmark must document its
sampling, licensing/consent and hardware before drawing engine conclusions.

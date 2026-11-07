# Verified collection comparison (M5B extension)

Reports now also include measured all-outcome service costs and an explicitly
simulated serial replay. For a single collection use `lecture_copilot.asr.readiness`;
see [classroom acceptance](classroom_acceptance.md) for commands and interpretation.
The ordinary comparison command still requires two to eight collections.

Compare two to eight completed [local collection](asr_collection.md) directories
without manually joining run arrays or invoking an ASR model:

```bash
python -m lecture_copilot.asr.compare corpus.json audio-files.json /path/to/run-a /path/to/run-b --audio-root /path/to/clips --output-dir /path/to/comparison
```

Windows native directory paths are supported. Audio mapping paths remain relative
POSIX paths. Only the ordinary project dependencies are needed; this command does
not import native model services, download models, retry recognition or contact a
cloud provider. Collect each model/configuration into its own directory and use a
unique run ID. An incomplete collection must be resumed before comparison.

## Verification and fair scoring

The command rechecks every current PCM clip against the corpus hash and duration,
then reads each authoritative `receipts.sqlite3` in a read-only transaction. It
validates the pinned corpus/mapping fingerprints, checksummed header and complete
ordered receipts, exact engine/version/model identity and original source
filename/size/hash/duration. Derived `runs.json`, `evidence.jsonl` and prior reports
are not trusted and need not exist. Repeated directories, database symlink/hardlink
aliases and duplicate run IDs are rejected. Checksums check consistency; they do
not establish signed authenticity or independently verify a human reference.

All runs use the intersection of successful samples for weighted WER/CER,
grounded terminology recall and inference real-time factor. Failure/timeout
coverage includes every corpus sample, including those excluded from scoring.
An empty intersection produces N/A rates, never a misleading perfect score.
Group tables include full corpus counts alongside scored counts. Inference time
comes from the original provider; the separately labelled sum of service-call
times includes all outcomes, decoding, lazy startup/rebuild and verification.
Neither includes whole-run preflight, hashing or export. Hardware/runtime,
worker mode, timeout, model assets and configuration are retained for review;
the report does not infer an engine winner.

## Outputs and privacy

Use an empty or dedicated output directory separate from input collections and
outside the audio root. Input manifests cannot be inside the output directory.
Unrelated files and linked output artifacts are rejected. A SQLite coordination
lock prevents concurrent exporters and fails promptly if busy. All evidence,
scoring and serialization checks complete before outputs are created. Individual
files use atomic replacement; the three-file bundle is not one transaction. If
interrupted, rerun the same command to regenerate the bundle and remove orphaned
export temporary files under the lock.

| File | Contents |
| --- | --- |
| `comparison.html` | Responsive, standalone report with scores, grouped metrics, outcomes and provenance |
| `report.json` | Scoring data plus original header/receipt hashes, plan and failure codes |
| `runs.json` | Combined source-bound predictions, including private original speech |
| `collection-lock.sqlite3` | Export coordination only |

Open `comparison.html` locally in a browser. It requires no server, scripts or
remote assets; all evidence labels are escaped. HTML and report JSON omit
transcript/reference text, but labels, configuration and source provenance can
still be private. Sharing an output directory also shares the raw `runs.json`.
Source databases are never modified by this command.

Limits: 2–8 collections, 1–128 clips per corpus, 4 MiB input manifests and combined
run export, 128 MiB database file, 256 KiB header, 2 MiB per receipt and 64 MiB total
receipt blobs per collection. Existing transcript-unit and scoring-work budgets
also apply. Oversized comparisons fail without automatic truncation. CLI errors
omit private paths/text; failure exits 2 and Ctrl+C exits 130.

Deterministic tests exercise the collector-to-comparison pipeline, distinct model
identities, weighted scores, failure intersections, timing definitions, modified
sources/evidence, read-only replay, aliases, output protection, busy locks,
interrupted exports and hostile HTML labels. These generated PCM/invented-text
fixtures verify the workflow only. M5C representative licensed Indian-English and
consented lecture measurements with human-reviewed references remain pending.

## Executable metric gates

Recompute the proposed finalization thresholds from the original corpus and private
run predictions, rather than trusting an edited report:

```bash
python -m lecture_copilot.asr.quality corpus.json private-runs.json \
  --baseline baseline --candidate candidate --output new-quality-gates.json
```

Exit codes: 0 means the metric checks pass; 1 means at least one check fails and
the report is still written; 2 means invalid input or an existing/unwritable output.
Outputs must be new files. Audio hashes must match the corpus. Only the two selected
runs determine their shared coverage; unrelated failed runs do not remove samples.

The checks require complete paired coverage, global WER ≤10%, grounded term recall
≥95%, each accent/subject/speaker group WER ≤15%, and group WER regression ≤1
percentage point. Empty references or missing terms are unavailable evidence and
cannot silently become perfect scores. Speaker checks are deliberately conservative
and can flag a very small group; read its denominator before interpreting it.

`metric_gates_passed` never implies `release_approved`: the latter remains false.
The tool cannot verify a caller's accent labels, reference quality, independent
source breadth, sufficient sample size, Chinese semantics, browser cadence or
one-hour endurance. Those retain their separate acceptance gates.

`tools/benchmark_domain_asr.py` supports 2–8 explicitly named roles through `run`,
with explicit `hinted_roles` (the compatibility default is `{'hinted'}`). The CLI
retains four roles and defaults to `--hinted-model formal`, pairing formal small
with/without hints. Use `--hinted-model candidate` explicitly to measure the
candidate's supported or rejected hint profile; this never bypasses the guard.
All audio is verified and privately staged before warmup. References enter only
offline scoring; recipes must come from independently established course material.
Role order rotates per clip, and warmups are excluded from request measurements.

Use a fresh private output folder. `private-receipts.jsonl` records each completed
or typed failed call with flush/fsync. Failure rows contain a safe `failure_code`,
status and elapsed request time, with `result: null`; they contain no invented
transcript or successful inference time. `private-runs.json` accounts for every
sample. Both private files may contain speech from successful calls and must not
be published with the transcript-free `report.json`.

Typed hint rejection, ASR timeout, unavailability and failure preserve incomplete
coverage while other calls continue. Unknown exceptions, invalid successful
receipts, journal errors and warmup failure still abort. Use a bounded worker and
an outer process deadline: this harness does not itself interrupt native calls.
A final report can be exported even when comparisons are incomplete; inspect
`complete_comparison` and all role coverage. Shared-success scoring with no common
samples returns null WER, not a perfect zero. All-failed roles retain declared
model identity only. No automatic retries or resume are performed.

`input-receipt.json` alone or an unfinished journal cannot establish a completed
comparison. The journal is not signed. This is serial inference measurement, not
browser latency. See [formal hint evidence](round3c_formal_hints_20261021.md).


`run(..., role_hints={role: {sample_id: recipe}}, hinted_roles={...})` supports
paired comparisons of distinct hint policies on the same input. When supplied,
`role_hints` must cover exactly the hinted roles and every corpus sample; invalid
recipes fail before warmup. `hint_recipes_sha256` preserves the legacy input
fingerprints and `role_hint_recipes_sha256` identifies each role's effective
recipes. Provider calls receive deep copies; a provider that changes the expected
recipe in place cannot create a successful measurement. CLI behavior is unchanged.

# Source-bound multi-run English ASR evaluation (M5A)

This offline tool compares saved original ASR predictions against one explicitly
curated English reference corpus. It does not load an ASR model, call a network
service, download a dataset or modify transcripts. M5A completes the comparison
contract; representative Indian-English accuracy remains unmeasured.

```bash
python -m lecture_copilot.asr.evaluation corpus.json runs.json --output report.json
```

Use the checked-in synthetic fixture to inspect the format:

```bash
python tools/benchmark_asr_fixture.py /tmp/asr-demo --write-audio
python -m lecture_copilot.asr.evaluation /tmp/asr-demo/corpus.json /tmp/asr-demo/runs.json --output /tmp/asr-demo/rechecked.json
```

On Windows, replace `/tmp/asr-demo` with a temporary local directory. Supported
project Python versions remain 3.11–3.13. The fixture uses generated PCM without
speech, invented reference text, predictions and timings; it verifies arithmetic
and failure handling only. Its hashes bind reproducible fixture bytes, not real
speaker evidence, and its accent label explicitly states that it is synthetic.

## Corpus and source identity

`corpus.json` is an `EvaluationCorpus` schema-version-1 object. It requires a
corpus ID, evidence kind (`synthetic`, `public`, `consented`) and 1–128 unique
samples. Language is `en`. Each sample records:

- unique sample ID and SHA-256 of the exact audio bytes used for recognition;
- duration in seconds (at least one 16 kHz sample, at most 300 seconds);
- untouched human reference text, at most 20,000 characters;
- declared accent, subject and pseudonymous speaker ID;
- provenance dataset/item plus an explicit permission or license note;
- up to 32 distinct terminology phrases grounded in that reference.

Duplicate audio hashes are rejected to avoid counting the same source twice.
Metadata and permissions are declared by the corpus author; the evaluator does
not certify them. Keep source audio and human annotation records separately.
Curate and review references before using real measurements. Do not derive
reference text from the engine being tested. Acoustic conditions, speaker balance,
noise, recording device and subject mix matter to any later conclusion.

## Run contract and fair comparison

`runs.json` wraps 1–8 runs. Each run records a unique ID, engine, model name,
engine version, optional model hash, configuration/hardware note and predictions.
Every run must account for every corpus sample exactly once with the same audio
hash. Omitted, duplicated, unknown or mismatched predictions are rejected.

A completed prediction contains untouched `raw_text` (empty is valid for silence)
and nonnegative measured `inference_seconds`, capped at 86,400 seconds. `failed`
and `timeout` predictions must have neither scored text nor successful inference
time. Failure reasons and private provider messages are intentionally absent.
`prediction_from_result(sample, result)` converts the existing validated raw ASR
result, checking English language, source hash and duration within one sample.
It rejects corrected text and does not repair the hypothesis with course context.
For manually authored runs, hashes/timings are declarations; the tool cannot
independently verify execution or that the hypothesis came from that audio.

All engines receive the same **intersection of completed samples** for WER, CER,
term recall and inference timing. Every run still reports full-corpus completed,
failed and timeout counts. A success from one engine is excluded from every
engine's scores if another engine failed that sample. Empty intersection produces
zero scored samples and null rates. `complete_comparison` is false whenever any
sample is excluded. This avoids silently comparing different successful subsets;
it does not make a partially completed comparison representative. No engine is
automatically ranked or recommended.

## Metrics and reproducibility

- WER and CER reuse the existing fixed NFKC/casefold normalization and
  punctuation/symbol-to-space policy. Original inputs remain unchanged. CER
  removes normalized spaces. Aggregate rates use summed operation counts and
  reference units, never the mean of per-sample percentages.
- Empty references have null individual error rates. Insertions on silence still
  contribute to aggregate numerators where other samples supply reference units;
  rates may exceed 1. Reports retain insertions, substitutions and deletions.
- Term recall counts distinct reference-listed phrases retained as contiguous
  normalized word-token sequences. It is lexical retention, not semantic accuracy,
  translation quality, quantity accuracy or a guarantee of technical correctness.
- Real-time factor is summed inference seconds divided by summed audio seconds
  on the same shared samples. It excludes loading, normalization, queueing,
  transport, UI latency and failed calls. Compare like-for-like hardware/settings.
- Reports include per-sample scores, accent/subject/speaker groups with original
  corpus group sizes, source provenance, corpus/run fingerprints and Python's
  Unicode database version. Group counts show how much of a group was scored.
  Identical validated inputs on the same Unicode version produce identical reports.

Each input read is bounded to 4 MiB. Each completed reference/hypothesis is bounded
to 2,000 normalized word/character units. The complete multi-run comparison has
an 8,000,000-cell work budget checked before scoring. Larger corpora must be
split deliberately; aggregate operation counts across batches for weighted rates.
The CLI refuses to overwrite either input and emits generic private errors on
invalid evidence. Reports omit reference/hypothesis text, but metadata and
fingerprints can still be sensitive: share them only as intended.

## Next measurements

The [M5B local collector](asr_collection.md) now produces source-bound run files
from local PCM audio with durable resume and private original evidence.

M5C remains pending: licensed public Indian-English samples and consented lecture
samples, independently reviewed references, consistent local engine settings,
measured runtime and failure evidence. Only after that can we claim comparative
accuracy or choose an engine for an accent or subject. No real data is implied by
the synthetic report under `benchmarks/asr_evaluation/`.

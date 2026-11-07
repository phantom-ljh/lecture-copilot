# Numeric review and annotated quality checks — M7C

## Runtime numeric review

Successful translation responses now include additive `numeric_review` metadata.
Both manual and automatic Chinese panels show the review; downloads retain it with
exact original ASR/source and translated text. No text or model output is rewritten.

Historical policy `arabic-decimal-presence-v1` compares multisets of decimal values written with
0–9 digits after Unicode NFKC normalization. Comma or single-space thousands groups,
leading zeros, decimal trailing zeros, mathematical minus (−) and signed zero are normalized using
Decimal, without float rounding. Thus `$2,000`, `2 000` and `２０００．００` can match.
Signs and repeated occurrences matter: `-2.5` versus `2.5`, `5` versus `50`, and two
occurrences versus one occurrence require review. Numbers adjacent to Chinese/ASCII
unit names can be recognized. Embedded identifiers, scientific notation and malformed
comma grouping are deliberately outside the policy.

New runtime reviews use `scaled-number-presence-v2`. It adds standard e/E scientific
notation (signed exponent up to three digits), English thousand/million/billion/trillion,
and Chinese 万/百万/千万/亿/万亿. Percent, per cent, %, and 百分之 normalize to their
fractional value: `5 percent`, `百分之5` and `0.05` match; `5%` and `5` do not.
Exact Decimal tuple exponent shifts preserve long values without precision rounding.
Chinese 千 is not treated as a multiplier because of unit names such as 千米.
Unsupported scientific exponents are skipped, not partially extracted.

Saved receipts are checked using their recorded policy; omitted policy retains the
historical v1 default. Both known versions are accepted by the classroom client;
unknown policies are rejected. Existing cached records are not migrated or rewritten.
The offline `annotated-variant-presence-v1` benchmark deliberately retains numeric v1
so archived reports can still be reproduced exactly.

Fields: `source_numbers`, `target_numbers`, `unmatched_source_numbers`,
`unexpected_target_numbers`, `requires_review`, and `policy`. A stored review must
recompute identically from its exact source and target; mismatched review metadata
is rejected when validating a saved TranslationResult. The endpoint recomputes review
rather than trusting a provider's labels.

A warning means numeric surface forms could not be directly matched, not confirmed
omission or semantic error. Chinese words such as 两千, currency/unit conversion,
fractions such as `1/2`, powers such as `10^3`, unsupported scientific notation,
and Chinese numeral words can require review even when correct. Space-separated three-digit groups are interpreted as
thousands formatting and could instead be separate values. A number associated with
the wrong concept, wrong currency/unit, negation or sentence may still match.
No warning does not certify accuracy; UI wording keeps this limitation visible.
No ASR word-to-number conversion or automatic glossary correction is performed.

## Offline annotated benchmark

Run without model dependencies, network access or a translation provider:

```bash
python -m lecture_copilot.translation.benchmark \
  benchmarks/translation_presence_samples.json --output /tmp/translation-review.json
```

Input is a JSON list of 1–128 uniquely named samples, at most 4 MiB. Each sample has
`sample_id`, `subject` (accounting/physics/law/general), human `reference_text`, exact
observed `source_text`, exact `translated_text`, and 1–16 annotated `facts`. Source
texts are bounded at 6000 characters, target at 30000. Each fact has a unique name,
`kind` (term/quantity), and 1–8 approved source/target variants, each 1–128 characters.
Facts must occur in the human reference via at least one approved source variant.
Empty observations remain missing checks rather than disappearing from denominators.

An optional complete `translation_result` preserves engine/version, source/model/
tokenizer hashes, chunks and review. It must match the exact observed source/target.
No audio provenance is inferred from a caller-supplied text pair. Use the separate
[ASR WER/CER harness](audio_capture.md) for reference/hypothesis transcript scoring;
this benchmark does not establish Indian-English accent performance.

Policy `annotated-variant-presence-v1` reports approved source and target variants
found for each fact, alongside reference→source and source→target numeric reviews.
It preserves all three input texts and SHA256 fingerprints. Counts are explicitly
named missing-approved-variant counts, not translation accuracy. Source missing
and target missing checks remain separate to help triage ASR versus translation.
ASCII boundaries avoid cost/costs and 5/50/5.0 confusion; CJK variants can occur inside
larger phrases. NFKC, case and whitespace normalization apply only during matching.

Presence does not establish meaning, context, completeness, amount roles or correct
negation. Approved variants are incomplete and valid unseen paraphrases can be flagged.
A quantity written in a different valid format can require another reviewed variant.
The supplied corpus is eight author-created sentences / 19 annotated facts across
accounting, physics, law and general topics. It is a functional smoke corpus, not a
representative dataset, a teacher accent benchmark or a model leaderboard. The
provided Chinese texts are test references, not claimed engine outputs.

The CLI returns JSON or writes `--output`. Schema/size/duplicate/annotation errors exit
2 and omit private input values from stderr. Review flags do not change the CLI exit
status to failure: they require human interpretation. Output contains exact submitted
texts, so keep private reports in an appropriate private location.

## Recorded model smoke

`benchmarks/translation_model_smoke.json` preserves a real offline run of the eight
English samples through the configured OPUS-MT CTranslate2 model. Model.bin SHA256
is `f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9`, engine 4.8.2.
The report was rescored after explicitly accepting valid `2 000` amount formatting.
All 19 English annotated facts were present; two target facts lacked their approved
professional variants: expense produced 支出 instead of 费用; legal acceptance produced
接受 instead of 承诺. Decimal values matched after thousands-spacing normalization.
These are review candidates, not adjudicated semantic error rates. This corpus did
not reproduce the longer lecture's earlier amount omission and does not refute it.
ASR robustness, longer texts, numeric roles and independent human evaluation remain
necessary before claiming production translation quality.


## Frozen course diagnostics (round 4b)

The 100-unit suite and 20 five-unit windows in `benchmarks/round4b-20261022/`
are assistant-authored, human-review-pending diagnostics. `translation.review_suite`
validates input fingerprints and complete coverage before inference, journals every
attempt and leaves unexecuted entries in the denominator. `report.json` holds 100
native isolated outputs; `context-native.jsonl` holds 20 additional translations of
the same material. These are not 120 independent samples or summary outputs.
The offline `review.html` shows both conditions and pending summary evidence.
See `round4b_translation_diagnostics_20261022.md` for observed terminology/unit errors,
model binding, reproduction commands and the still-open semantic acceptance gate.

## Offline paired candidate diagnostics

`translation.candidate_evaluation.run_pair` accepts the frozen suite, two services
keyed `baseline` and `candidate`, a new journal path, role-specific result classes
derived from `TranslationResult`, and pinned fingerprints containing exactly
`model_sha256`, `tokenizer_sha256`, and `engine_version`. Each service must enforce
its own timeout, and the caller must close both services in a `finally` block.
Only known translation failures become redacted receipts; source, schema and
fingerprint mismatches abort while retaining previously fsynced entries.

Pass the parsed journal and the same bindings to `evaluate_pair`. Optional probes
contain `unit_id`, `concept`, and a nonempty `target_variants` list; freeze these
before inference and disclose how they were selected. Variant presence is a
diagnostic, not a semantic score. Missing outputs remain unmeasured, all 100 units
remain in each denominator, and warm latency excludes the first unit per role.
Neither repeated runs nor paired models increase the unique sample count.
Candidate adapters and their model acquisition/license checks remain separate;
this module does not select a production backend. See
`round4c_recovery_20261023.md` for the recovery boundary and outstanding native runs.


## MADLAD candidate adapter (round 4d)

`translation.madlad_candidate` provides an offline-only CPU int8 service. It uses
its own typed result identity (`ctranslate2-t5`, `madlad400-3b-candidate`, target
`zh`), shared bounded decoding/recovery and the killable warm worker. The default
Marian schema and application backend selection remain unchanged. Before paired
measurement, the frozen 100 inputs matched an independent Transformers 4.46.3
T5Tokenizer check. See `round4d_translation_candidate_20261023.md` and
`benchmarks/round4d-20261023/` for pinned acquisition, raw receipts and the measured
quality/latency tradeoff. Tokenizer parity and selected term probes do not establish
semantic correctness or production readiness.

## Context and backlog diagnostics (round 4e)

`context_evaluation.context_batch` derives twenty five-sentence inputs from the
frozen suite, preserving sentence IDs, order and exact source text. Each batch hash
binds the parent suite and window mapping. Inputs beyond the service text limit are
rejected before inference. Window-level term presence is not per-sentence alignment;
this diagnostic does not register context batching as a real-time backend.

`queue_projection.project_queue` repeats a bounded trace of measured service times
under a constant-arrival, single-worker FIFO assumption. It reports waiting,
response time, unfinished requests and drain time without sleeping or running an
hour of inference. Prewarming only changes the initial service cost in this model.
Never report this projection as a live endurance pass or browser latency result.
See `round4e_context_and_backlog_20261024.md` for the measured/context distinction.


## Bounded formal admission (round 4f)

Both plain-text translation and uncached saved-chunk translation share one executing
slot and at most one queued request per application process. A full admission gate
or two seconds waiting for execution returns HTTP 429 with Retry-After: 1. Cached
chunk receipts remain readable; retries retain exact-source validation and do not
repeat committed work. Structured AnyIO cancellation keeps running worker ownership
until thread completion. Existing native inference timeouts still apply separately.

The UI explains that source material is retained and does not automatically loop on
429. Automatic Chinese translation may pause under overload; English and recording
continue under the existing behavior. This is bounded backpressure, not a model
speedup or a real-time coverage guarantee. Slow quality candidates remain offline.
See `stage_review_20261025.md` for stage gates and controlled HTTP evidence.

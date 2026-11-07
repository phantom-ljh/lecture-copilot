# English candidate code audit and alignment-retry encoder reuse

## What was inspected and reused

Reviewed the installed faster-whisper **1.2.1** implementation of `transcribe`,
`generate_segments`, `generate_with_fallback`, `encode` and word alignment, and
the pinned `Systran/faster-distil-whisper-small.en` configuration, tokenizer,
preprocessor and model card. Both models use the same native engine, not separate
Python inference implementations. Reviewed the original Distil-Whisper model
card and reference inference examples as well.

Sources:

- https://github.com/SYSTRAN/faster-whisper/blob/v1.2.1/faster_whisper/transcribe.py
- https://github.com/huggingface/distil-whisper
- https://huggingface.co/distil-whisper/distil-small.en
- https://huggingface.co/Systran/faster-distil-whisper-small.en/tree/ef77d90526ccd62cde3808ee70626a01e5cf83e4

The installed upstream `transcribe.py` SHA-256 is
`5d5ffb00018561d3d529b2c72e1d9f5fff055bea725f3cccc7c6c67f5cc8ffe4`.
Its complete MIT notice is retained in
`src/lecture_copilot/asr/faster-whisper-MIT.txt` (SHA-256
`af6798135e729f8aa6c853936d037dfdea449734d26b8ea6a89805fca758c0d5`),
next to the adapted module so it accompanies the package source. Candidate
weights are MIT licensed, pinned and acquired as recorded in the previous
[model evaluation](new_lecture3_native_20261017.md). No new runtime dependency,
paid service, account, GPU or end-user model installation is introduced.

| Upstream mechanism | Decision |
| --- | --- |
| Reuse `encoder_output` when the acoustic input has not changed | Adapt the native reuse pattern across our one bounded timestamp-alignment retry |
| Independent short-window decoding, `condition_on_previous_text=False` | Already present; no new gain claimed |
| Distilled decoder architecture and trained weights | Cannot be transplanted into Whisper-small by copying inference Python |
| Model-specific `alignment_heads`, token suppression IDs and tokenizer | Retain each model's own pinned files; copying IDs between multilingual and English models would be incorrect |
| Example `num_beams=1` / `max_new_tokens=128` | Not adopted: examples do not establish accuracy or truncation safety for our lectures |

This is a small adaptation of an upstream reuse pattern through the upstream
API, rather than a fork of the complete decoder. The native encoder, beam search,
fallback temperatures and word alignment continue to run in faster-whisper /
CTranslate2. Model weights and all recognition parameters are unchanged within
each comparison.

## Implementation bounds

Previously, a segment ending beyond the audio duration triggered a second
`transcribe` call with word alignment, repeating the encoder computation. The
provider now creates a context-local scope for requests of at most 30 seconds
that can take this retry. `RetryEncoderMixin` delegates the first encode to the
native implementation and retains one feature snapshot and one encoder result.
Only after the alignment retry starts can a shape- and value-identical float32
feature matrix reuse that result. Changed features invoke the native encoder.

The feature snapshot is limited to one standard 80/128-channel, 3000-frame window
(at most 1.536 MB); only one encoded window is retained. Longer requests and
requests aligned on the first pass bypass this cache. It never caches generated
text, decoder state or a different request's acoustic representation. Context
tokens separate models, nested scopes and concurrent callers. Both retained
objects are cleared in `finally`, including failure paths. The existing worker
still serializes native CPU jobs. This does not add request concurrency.

The constructor switch `reuse_retry_encoder=False` reproduces the earlier
implementation for comparisons. The candidate code enables reuse by default;
model selection remains explicit. Existing raw/recovered transcript provenance,
timestamp checks, uncertain-text handling and server-side inference remain in
effect. The generic benchmark's `production_policy_changed=false` field means
the benchmark does not change the running service; it is not a deployment claim.

## Native evaluation

Use the same verified MIT 8.04 lecture 3 video and publisher captions described
in the previous evaluation: noncommercial local evaluation under MIT OCW
CC BY-NC-SA 4.0, attribution retained, no media/caption redistribution or training.
This is reused audio, not a newly downloaded source or new accent. CPU int8,
two threads, beam5, VAD, native temperature fallback; faster-whisper 1.2.1 /
CTranslate2 4.8.3. Same weights per pair, alternating policy order, warmups
excluded. Models and subsets were measured sequentially, without pytest CPU
contention; wall time can still vary on this shared host.

The spread study uses sequences `4,5,40,41,80,81,120,121,160,161,200,201`:
12 fixed 15-second windows, 391 caption reference words. Results:

| Model | Original ASR total | Reuse ASR total | Reduction | Original / reuse maximum | Segmented caption WER, both policies |
| --- | --- | --- | --- | --- | --- |
| Whisper-small | 38.834s | 37.522s | 3.38% | 6.580s / 5.809s | 109/391 = 27.88% |
| Distilled English | 31.431s | 27.335s | 13.03% | 4.952s / 3.310s | 103/391 = 26.34% |

Each model's 12 original/reuse transcript hashes match exactly. The existing
model only triggered one alignment retry in this subset, while the English
candidate triggered three. Thus benefits depend on retry frequency. Several
non-retry windows were slower in the reuse run; this is not a universal per-call
speedup. Segmented WER includes cue boundary effects and an empty reference
window; it must not be read as general recognition accuracy.

The follow-up uses the contiguous first 120 seconds, sequences `0` through `7`.
It scores joined normalized hypotheses against joined references to avoid
artificial errors at internal 15-second boundaries. All timing is ASR service
processing only, excluding audio collection, translation, real network and UI.

| Model | Original mean ASR | Reuse mean ASR | Reduction | Original / reuse maximum | Joined caption WER, both policies |
| --- | --- | --- | --- | --- | --- |
| Whisper-small | 4.408s | 3.854s | 12.56% | 7.733s / 6.486s | 37/360 = 10.28% |
| Distilled English | 2.978s | 2.493s | 16.27% | 4.831s / 3.366s | 35/360 = 9.72% |

All eight transcript and segment/timestamp hashes match within each model.
Across all four runs there are 40 identical-text pairs, 80 measured ASR calls
and eight excluded warmup calls. The spread and introduction overlap at
sequences 4/5: total unique audio coverage is 270 seconds, not 300 seconds.
There are no failed or excluded measured pairs. Each subset has one paired run
per model; this is not a confidence interval or a repeated-trial distribution.

All reports contain counts, timings and transcript/segment hashes, not lecture
transcript bodies. The first spread runs record transcript hashes; the follow-up
adds segment hashes including timestamps. No Chinese semantic quality, browser
capture-to-display latency, Indian-English coverage, hour-long endurance or
commercial acceptance is established here. Any small candidate WER advantage is
from different model weights, not from encoder reuse, which preserves outputs.

## Reproduction and regression checks

```sh
.venv/bin/python -m tools.benchmark_encoder_reuse \
  --audio /path/hour.wav --captions /path/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture3.json \
  --model /path/models/faster-whisper-small --output /path/new-report.json
# Repeat with the pinned distilled English model; use
# --sequences 0,1,2,3,4,5,6,7 for the contiguous first 120s.
```

Numerical receipts accompany this document as
`benchmarks/public-caption-sources/mit-804-lecture3-encoder-reuse-*.json`.
Regression tests cover exact-input invalidation, request/model isolation,
concurrent context isolation, nested and failed scope cleanup, unsupported
feature layouts, provider wiring, long-input bypass, warmup exclusion and
text-free benchmark export.

Full structured JUnit report: **1278 cases, 1255 passed, 23 skipped, zero
failures/errors**, 107.15 seconds. Two serializer warnings are deliberate
invalid-correction fixtures. This adds 17 regression cases. Python compilation,
receipt SHA-256/equal-output checks and staged whitespace checks passed. Ruff
was not rerun because it segfaulted in this environment during earlier work.
No browser test or deployment was performed.

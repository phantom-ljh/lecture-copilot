# New video acquisition, native measurements and opt-in English preview profile

## New source and acquisition

Downloaded the complete **MIT 8.04 Spring 2013, Lecture 3: The Wave Function**,
Allan Adams / MIT OpenCourseWare. This is different from the previous lecture 2,
but has the same lecturer, course and general accent; it is not new accent or
Indian-English coverage.

- Official page: https://ocw.mit.edu/courses/8-04-quantum-physics-i-spring-2013/resources/lecture-3/
- Official-page download, upgraded to HTTPS: https://archive.org/download/MIT8.04S13/MIT8_04S13_lec03_300k.mp4
- Duration: 4674.040s (77m54s); bytes: 260700730.
- Video SHA-256: `1ecc2ad85e31999e9dcaa82759da3562b0e3d7cbfbbf1c543018ca8f383ae7a7`.
- Publisher captions SHA-256: `6b24691d2f63279e212b4116c459521354d907a430bcf348283af3e039f84c27`.

MIT OCW CC BY-NC-SA 4.0 terms were checked on 2026-10-17:
https://ocw.mit.edu/pages/privacy-and-terms-of-use/ . Use is noncommercial local
evaluation, with attribution; no training, media/caption redistribution, or MIT
endorsement. Captions are an unreviewed publisher reference, not human acceptance
labels. Source URLs/hashes and acquisition records are committed; media and
weights remain outside the repository.

Existing pinned Whisper-small and OPUS-MT weights were reacquired and checked
against exact prior byte counts/SHA-256. Also acquired the optional English-only
`Systran/faster-distil-whisper-small.en`, revision
`ef77d90526ccd62cde3808ee70626a01e5cf83e4`, MIT license. Weight bytes 332308257,
SHA-256 `1187de3982cdcf962a2fb8f797e429fb4651b875b18fe9ce50b58b52fc9072b7`.
Verify the converted card/files and original model card:
https://huggingface.co/Systran/faster-distil-whisper-small.en/tree/ef77d90526ccd62cde3808ee70626a01e5cf83e4
and https://huggingface.co/distil-whisper/distil-small.en . Acquisition checked
the pinned Hub LFS hash for weights and Git blob IDs for smaller files, recording
their SHA-256 afterward. No paid service, account or GPU was used.

## New native results

CPU int8, two ASR threads, faster-whisper 1.2.1 / CTranslate2 4.8.3; sequential
warm services, beam5 unless specified. OPUS-MT translation is CPU int8, beam2,
two threads. Runtime and numerical receipts accompany this document.

**Continuous first 120 seconds**, eight consecutive 15s input chunks per trial, two
trials per model. Each trial has 360 reference words; repetition does not double
the independent reference coverage. Native ASR plus MT request processing:

| Measure | Existing Whisper-small | Distilled English candidate |
| --- | --- | --- |
| Publisher-caption word errors per trial | 37/360 (10.28%) | 35/360 (9.72%) |
| Substitution/deletion/insertion counts | 12 / 7 / 18 | 16 / 6 / 13 |
| Mean processing, 16 requests | 4.91s | 3.38s |
| Maximum processing | 9.13s | 5.81s |
| Repetition mean processing | 4.83s / 4.99s | 3.36s / 3.39s |
| Alignment retry count | 6 | 6 |

The observed mean processing reduction is about 31.3%. This **excludes the 15s
audio collection time**, real network transport and browser rendering. The tool
also records simulated first-sample waits; these are not measured browser
capture-to-display latency. English WER changes by only two words and candidate
substitutions increase; this is not a broad accuracy improvement or Chinese
translation semantic evaluation. Translation source bindings were checked.

**Spread-window study**: twelve fixed 15s windows, paired around minutes 1, 10,
20, 30, 40 and 50, 180s unique audio. Warm ASR total was 35.81s -> 30.57s;
maximum 6.62s -> 4.55s. Cue-midpoint segmented WER was 109/391 (27.88%) ->
103/391 (26.34%). These segmented numbers include boundary effects and an empty
publisher-reference window, so they are not interchangeable with continuous
120s WER. Two windows have more candidate errors. Caption correctness and silent-
window hallucinations were not human adjudicated. The separate beam5/beam3
comparison only reduced ASR total 36.53s -> 35.12s (3.9%); no further default beam
promotion is justified.

**Actual preview HTTP loopback**, existing beam3/rolling-alignment profile:
on the introductory 12s excerpt, three warm fresh growing/rolling requests per
model (cold first frame and identical final request excluded), English mean
2.43s -> 1.95s; bilingual mean 2.58s -> 2.10s. This is a small single-run sample.
It includes actual native inference and HTTP, without HTTPS/browser/capture.

At source offset 900s, the existing model's growing 9s request timed out with
HTTP 504 in all three attempts. The candidate completed that excerpt, including
an additional aligned-word/agreement run; its final exact duplicate reused ASR.
Failures are not discarded or converted into fast results. Two initial failures
were observed in stderr before the probe's reporting fix; the third validates
the revised tool's saved failure receipt, retaining the first two successful
requests, failure stage/status and cleanup. No further timeout retries were run.
No matched mean is claimed for that failed baseline excerpt.

Runs were sequential on a shared host without confidence intervals. The first
120s models were measured in separate two-trial runs, not fully interleaved.
Spread models alternated paired order. No real browser, hour-long endurance,
Chinese semantic quality, unseen accent generalization or commercial acceptance
is established by these measurements.

## Implementation and operator use

Add an optional `preview_asr_model_path`, default unset. When provided, only the
provisional preview uses that server model; formal ASR retains `asr_model_path`.
Add an explicitly experimental English preview entry to the anonymous, pinned
model installer with weight-hash verification. No automatic model download or
default model change occurs; no new classroom controls are added.

Server operator commands (not installation on end users' computers):

```sh
lecture-copilot-models install asr-preview-en-experimental --directory /srv/models/preview-en
export LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH=/srv/models/preview-en
# Restart the service; retain the existing multilingual ASR_MODEL_PATH.
```

This candidate is for English provisional speech only. Roll back by unsetting
`LECTURE_COPILOT_PREVIEW_ASR_MODEL_PATH` and restarting. Existing opt-in live
preview, CPU/beam flags, raw/uncertain transcript separation, source binding,
cache/session isolation and formal-priority admission remain in effect.

The preview probe pins both model paths, records model identity/hash and verifies
native receipts against the requested weights. It now saves partial failure
receipts with a nonzero exit code instead of losing earlier successful timings.
Failure records contain bounded type/status fields, not private URLs or model
diagnostics. The cadence probe adds `--cadences 15` for bounded two-trial model
comparisons; its default 5/15 exploration remains available.

Reproduce with `tools/benchmark_asr_models.py`, `tools/benchmark_asr_beam.py`,
`tools/benchmark_short_cadence.py --cadences 15` and
`tools/benchmark_preview_stream.py --preview-asr-model /srv/models/preview-en`.
All require explicit local audio/model inputs and a new output path. See their
`--help` and `benchmarks/public-caption-sources/mit-804-lecture3-*.json` for
selection, source provenance, hashes, per-request work, aggregate and runtime.

Canonical hour extraction from the verified downloaded video:

```sh
ffmpeg -nostdin -v error -i video.mp4 -vn -ac 1 \
  -af 'aresample=16000,atrim=end_sample=57600000' -c:a pcm_s16le hour.wav
```

The spread-window sequence list for both beam/model comparisons is
`4,5,40,41,80,81,120,121,160,161,200,201`. Preview excerpts start at 0s and 900s;
the optional aligned-word smoke uses 900s. All native runs finished before pytest
was started, so regression tests did not compete with the measured model work.

Validation: 44 targeted checks passed. Full pytest was confirmed against its
structured JUnit report: 1261 cases, 1238 passed, 23 skipped, zero failures/errors.
Two serializer warnings are deliberate invalid-correction fixtures. Python
compilation and staged whitespace checks passed. Plain-text output was incomplete
during earlier observations; only the complete structured run is used here.

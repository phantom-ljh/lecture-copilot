# Short English text-token decoding: upstream review and native pilot

## Upstream review and selected mechanism

Reviewed the following primary sources and the installed faster-whisper 1.2.1
implementation before adoption:

| Source | Applicable mechanism and decision |
| --- | --- |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), installed `transcribe.py` | Reuse native `without_timestamps=True`, which the batched pipeline already exposes, for explicitly selected short English windows. Keep native VAD source-time restoration and fallback; do not import the batch scheduler. |
| [Distil-Whisper model card](https://huggingface.co/distil-whisper/distil-small.en) | Compare the same short-form policy with the existing pinned English candidate as well as Whisper-small; a model card's performance claims are not our CPU measurements. |
| [OpenAI Whisper source](https://github.com/openai/whisper/blob/main/whisper/transcribe.py) | Review upstream decoding/fallback and timestamp handling; retain the existing native fallback rather than disabling it for a speed claim. No new OpenAI service or code fork. |
| [Silero VAD](https://github.com/snakers4/silero-vad), installed faster-whisper `vad.py` | Review speech detection and source timestamp mapping. Retain existing thresholds/padding; aggressive silence trimming is not justified by the current missing-word risk. |

faster-whisper and the pinned Distil-Whisper model are MIT licensed. The Silero
project publishes under MIT; no standalone Silero package, new model or dependency
was added. The retained complete faster-whisper notice is next to our adapter in
`src/lecture_copilot/asr/faster-whisper-MIT.txt`. This change calls existing native
APIs and adds bounded integration code; it does not copy model-specific token IDs,
alignment heads, distillation weights, or a complete upstream decoder into our
model. There is no new paid service, account, GPU or end-user model installation.

Installed source SHA-256:

- `transcribe.py`: `5d5ffb00018561d3d529b2c72e1d9f5fff055bea725f3cccc7c6c67f5cc8ffe4`
- `vad.py`: `37a9c774aefdd3162d936b896c8dcf5571b2ed938d65bffecfd631770049a18d`

## Integration and guardrails

`FasterWhisperProvider(short_text_decode=True)` selects text-token decoding only
for explicit English inputs of at most 15 seconds. Other languages, automatic
language detection and longer inputs retain timestamp-token decoding. The option
defaults to false. Formal workers are not switched by the preview setting.

For text-only decoding, native segments describe coarse acoustic spans. They are
not precise word timings. Explicit native word alignment remains available for
word agreement; the rolling-nine-second first-alignment heuristic is skipped
when precise words were not requested. Native timestamp bounds, raw/uncertain
text provenance, beam width, VAD and fallback remain in force. No timestamp is
clamped, and no caption text is fed to the decoder.

`ASRDecodeTiming.text_token_decode` records the actual native option. Older
receipts default to false. Receipt validation rejects this mode outside short
English windows. Preview checks that the native receipt matches the selected
profile before caching or emitting it. Both stream stages retain the same raw
receipt; model/source binding and cache isolation continue to apply.

Server operator opt-in, with existing HTTPS/model configuration:

```sh
export LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=true
export LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE=true
# Restart the server. Existing formal ASR is unchanged.
```

Roll back by unsetting `LECTURE_COPILOT_ENABLE_PREVIEW_TEXT_DECODE` and restarting.
No classroom UI option or automatic model download is added. Keep this policy
opt-in pending broader courses/accents and missing-word evaluation. In particular,
combining it with word agreement is functional but not a low-latency profile in
the measured sample below.

## Same-weight native ASR comparisons

Reused the verified MIT 8.04 Spring 2013 lecture 3 video and publisher captions,
with source/acquisition/model provenance in
[the previous model evaluation](new_lecture3_native_20261017.md). This is
noncommercial local evaluation under MIT OCW CC BY-NC-SA 4.0, with attribution;
no training, media/caption redistribution, new video or new accent claim.

CPU int8, two ASR threads, beam5, native temperature fallback, VAD and the
previous request-scoped encoder-reuse optimization in both policies. Each paired
run alternates policy order; two warmup calls are excluded. Models and excerpts
are measured sequentially, without regression tests competing for CPU.

The primary error metric joins hypotheses/references within each contiguous
120-second excerpt, avoiding artificial internal 15-second boundary errors.
Raw reports also retain segmented errors; those can move in the opposite
direction. Published captions remain unreviewed reference labels.

| Excerpt / model | Mean ASR, timestamped → text only | Joined word errors / reference words | WER, timestamped → text only |
| --- | --- | --- | --- |
| First120s, small trial1 | 4.376s → 3.255s | 37 → 27 / 360 | 10.28% → 7.50% |
| First120s, small trial2 | 4.377s → 3.104s | 37 → 27 / 360 | 10.28% → 7.50% |
| 600–720s, small | 3.292s → 2.785s | 20 → 18 / 319 | 6.27% → 5.64% |
| First120s, English candidate | 2.723s → 2.265s | 35 → 35 / 360 | 9.72% → 9.72% |

The repeated introductory scores and per-window transcript hashes match their
corresponding first trial. The repeated audio is not new independent coverage.
Small-model introductions reduce substitutions12→8 and insertions18→8 but
increase deletions7→11. The middle excerpt changes substitutions6→6,
deletions8→9 and insertions6→3. Candidate total errors stay35, while deletions
increase6→10. Middle segmented errors worsen59→62 even though joined errors
improve20→18, demonstrating metric boundary sensitivity.

Sparse caption probe, sequences160/161: only six reference words over30s.
Extra hypothesis words13→8, processing4.172→4.373s (slower). The empty-reference
window still produces seven versus six words. An empty publisher caption is not
a human-verified silence label; this does not prove hallucinations are eliminated.

Five paired runs contain34 pairs,68 measured ASR calls and10 excluded warmups,
with270s unique ASR audio. No paired request failed or was excluded.

These are ASR service processing times, excluding audio collection, translation,
network and browser rendering. Improvements are pilot measurements on one
lecturer/course, not confidence intervals or general recognition accuracy.
Candidate substitutions/deletions/insertions and sparse-reference behavior must
be reviewed separately; reducing total errors does not mean every error type
or every window improves. No weights were trained or silently switched.

## Actual native HTTP preview

Same existing Whisper-small and OPUS-MT, CPU int8, beam3 preview, two threads.
Each probe uses the same growing/rolling 3/6/9-second windows ending at
3/6/9/12/12 seconds. Means below exclude the cold first call and exact final
duplicate. They include real HTTP loopback and native ASR/MT, not TLS, browser
capture or a remote network. The duplicate cache hit is never counted as fresh
recognition speed.

| Offset / profile | Status | Warm English mean | Warm bilingual mean |
| --- | --- | --- | --- |
| 0s, timestamped | Completed | 2.601s | 2.760s |
| 0s, text only | Completed | 2.111s | 2.251s |
| 900s, timestamped | HTTP504 on growing9s | Not a complete matched run | Not a complete matched run |
| 900s, text only | Completed | 1.874s | 1.907s |
| 900s, text + aligned words | Completed | 7.368s | 7.449s |

Each completed mean uses only three warm fresh requests, not a p95 estimate.
The word-aligned variant costs6.53–8.35s for those requests; its final duplicate
is a0.004s ASR cache hit and is excluded. There is no matched timestamped +
word-alignment baseline here, so this is not evidence of a regression against
that unmeasured profile. Across probes22HTTP requests complete and one fails.

Raw pilot receipts retain a legacy top-level `alignment_scope` label for the
requested rolling heuristic; the per-request alignment booleans show the actual
behavior. The probe has now been corrected to label text-only coarse spans and
all-window word alignment explicitly; raw timings/receipts were not rewritten.

The failed standard-mode 900s run is retained with its partial successful timings,
HTTP status, failed stage and cleanup, not scored as a fast success. The new mode
completed the selected excerpt; this does not establish that all timeout causes
are fixed. Translation binding and stage equality were checked, not Chinese
semantic quality. Native word agreement was independently recomputed, but its
confirmed prefix is still not a human correctness guarantee.

## Reproduction and validation

```sh
.venv/bin/python -m tools.benchmark_short_text_decode \
  --audio /path/hour.wav --captions /path/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture3.json \
  --model /path/models/faster-whisper-small --output /path/new-intro-report.json
# Middle: --sequences 40,41,42,43,44,45,46,47
# Sparse publisher reference: --sequences 160,161
# Candidate: supply the pinned faster-distil-whisper-small.en model directory.
```

The HTTP probe adds `--text-decode` to
`tools/benchmark_preview_stream.py`. It pins the environment flag, verifies native
mode/alignment/model receipts and saves failures. Use `--beam-size 3
--alignment-first --offset-seconds 0` or `900`, with explicit source/model/audio
paths; add `--word-agreement` only for the measured high-cost aligned variant.
All output paths must be new. Reports retain counts, hashes and timings, not
spoken transcript bodies. See `mit-804-lecture3-short-text-*.json` receipts.

Full structured JUnit: **1300 cases, 1277 passed, 23 skipped, zero failures or
errors**, 107.20s. This adds22 regression cases. Two deliberate invalid-correction
serializer warnings remain. The earlier targeted run passed66 tests; all later
added cases are covered by the full run. Python compilation, receipt SHA-256
integrity, repeated-trial transcript hashes and whitespace checks passed. Ruff
was not rerun after its earlier environment segfault. No browser test, merge or
deployment was performed. All native work finished before regression tests.

The first introductory pilot predates the new explicit decode-mode boolean in
its numeric diagnostics; its paired policy labels identify the selected option.
Subsequent runs include native decode-mode booleans. Raw pilot receipts are
retained as generated, with metadata evolution described above.

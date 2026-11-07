# Native VAD retention diagnostics and rejected quiet-threshold promotion

## Decision

Keep the existing native VAD policy. Lowering the short-English speech threshold
from0.5 to0.35 recovers one introductory word and removes one middle-excerpt
insertion, but adds four words in a sparse-caption excerpt. Pooled caption errors
increase53→55 over685 reference words. There is no demonstrated latency benefit.
The low-threshold policy is available only through an explicit provider option
for offline evaluation; it is not exposed as a production preview setting.
Preview now rejects an unselected experimental VAD receipt before caching or
emitting it. The existing short-text preview option remains default-off.

This round adds native retained-audio-duration diagnostics, bounded validation,
an offline paired VAD comparison and regression coverage. It does not promote a
new model, train weights, or claim an accuracy/latency improvement for the product.

## Upstream and reproducibility

Reviewed the installed faster-whisper1.2.1 `VadOptions` / speech timestamp code and
its primary source: https://github.com/SYSTRAN/faster-whisper/blob/master/faster_whisper/vad.py .
Silero context: https://github.com/snakers4/silero-vad . The installed source is the
pinned implementation used in evaluation, not an assumption about current master.

- `vad.py` SHA-256: `37a9c774aefdd3162d936b896c8dcf5571b2ed938d65bffecfd631770049a18d`.
- `transcribe.py`: `5d5ffb00018561d3d529b2c72e1d9f5fff055bea725f3cccc7c6c67f5cc8ffe4`.
- Complete MIT notice remains in `src/lecture_copilot/asr/faster-whisper-MIT.txt`.
- No new inference dependency, paid service, account, GPU or client model download.

The workspace initially contained the earlier#95 snapshot and a broken Python
executable link. Restored reviewed#96–#105 changes and verified the exact#105 tree
`248aeb1372f6d8197a3f3d952286f420100f295b` before developing. Restored the local
Python link and native packages. Reacquired the pinned Whisper-small files and
complete lecture3 video/captions using public HTTPS, checking every prior byte
count and SHA-256. Re-extracted the canonical hour WAV and checked SHA-256
`30b812059e9d59ee5dd5a9460f241a6fb70dccaa1d01290c0480d4b457f7f2d2`.
This is a fresh acquisition of the same source, not new speaker/accent coverage.

Source, license and model provenance remain in
[new lecture3 evaluation](new_lecture3_native_20261017.md). MIT OCW CC BY-NC-SA4.0
use is noncommercial local evaluation with attribution; no training, media or
caption redistribution. Model weights remain pinned and MIT licensed. Media and
weights are not committed.

Runtime: faster-whisper1.2.1, CTranslate2 4.8.3, ONNX Runtime1.31.0, NumPy2.5.4,
Python3.12.14; CPU int8, two threads, beam5. Three sequential native paired runs,
alternating policy order within each run, two warmups per run excluded. Both arms
use short-English text-token decoding, the same VAD padding/minimum-silence
settings, fallback, weights and encoder reuse. Only the configured threshold
changes; upstream derives its normal hysteresis end threshold from it.
Native work completed before regression tests.

## Results

Joined scoring within each contiguous excerpt avoids artificial internal15s
caption-boundary errors. All per-window segmented counts remain in raw reports.
Published captions are unreviewed reference labels, not human acceptance scores.

| Excerpt | Joined caption errors, native→low threshold | Mean ASR, native→low threshold |
| --- | --- | --- |
| First120s | 27→26 / 360 words | 2.859s→2.907s |
| 600–720s | 18→17 / 319 words | 2.710s→2.713s |
| 2400–2430s | 8→12 / 6 words | 1.938s→1.904s |

Introductory deletions11→10; middle insertions3→2; sparse insertions8→12.
The sparse empty-reference window retains six extra words in both arms. Retention
diagnostics show whether the actual kept waveform changed; seven of eight
introductory transcript hashes match, with one changed word-bearing window.

Three runs:18pairs,36measured ASR calls plus6excluded warmups,270s unique
audio; no failed/excluded measured pairs. This repeats prior evaluation regions.

The sparse excerpt has only six reference words over30s; extra recognized words
are reported as counts rather than a misleading recognition accuracy percentage.
The empty-caption window is not independently verified silence. Neither arm
eliminates extra words. Single paired runs on one speaker do not establish a
confidence interval or generalization to Indian English, noise or other courses.
All times are ASR service processing, excluding audio collection, MT, network,
TLS and browser display. No new preview HTTP, browser or hour-endurance test.

## Code and receipts

`FasterWhisperProvider(short_text_decode=True, short_vad_policy='retain_quiet')`
permits this explicit offline recipe. Invalid policies and use without explicit
text decoding are rejected before loading a model. Non-English, auto-detected
and longer-than15s inputs retain native VAD. Both native passes use the same
selected VAD options if timestamp recovery is needed.

`ASRDecodeTiming.vad_policy` records the applied recipe; `vad_retained_seconds`
records **seconds of input audio retained**, not CPU time spent in VAD. Older
receipts default to native/unknown. Retained duration must be finite, nonnegative
and no larger than source duration. Experimental recipes require a short-English
text-decode receipt. Raw text and rejected timestamp recovery provenance remain
separate and unchanged by diagnostics. Preview rejects a non-native policy even
when the source checksum and text-decode flag otherwise match.

Reproduce:

```sh
.venv/bin/python -m tools.benchmark_short_text_decode --compare-vad \
  --audio /path/hour.wav --captions /path/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture3.json \
  --model /path/models/faster-whisper-small --output /path/new-report.json
# Middle: --sequences 40,41,42,43,44,45,46,47
# Sparse: --sequences 160,161
```

The existing non-VAD comparison CLI behavior remains available. New receipts
are `mit-804-lecture3-vad-*-20261018.json`: acquisition, runtime/audit, three raw
paired reports and regression summary. Reports export hashes/counts/timings,
not spoken transcript bodies. Acquisition records identify the unchanged public
URLs and verified files.

Validation:61 initial targeted checks passed. Full structured JUnit confirms
**1315 cases,1292 passed,23 skipped,zero failures/errors**,107.34s, including
15 new cases. Two deliberate invalid-correction serializer warnings remain.
Compilation, receipt SHA-256 checks and whitespace checks passed. Ruff was not
rerun after its earlier environment segfault. No browser test, merge or deployment.

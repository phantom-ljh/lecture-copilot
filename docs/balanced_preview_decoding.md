# Preview beam width after the 2026-10-17 MIT retest

## Decision and product behavior

When the operator enables live preview, its default beam width is now 3. Formal
transcription retains beam 5 and the existing capture interval; default native
temperature fallback is retained in both paths. The temperature-zero candidate
remains disabled. The preview still uses three/six/nine-second rolling audio,
bounded latest-window scheduling, original source hashes and provisional labels.

The narrower preview search reduces work without removing its audio context.
Formal captions provide the independent higher-search result. This is a
provisional-path tradeoff; it does not promise equal quality on unseen accents,
noise, terminology or languages. No course context rewrites uncertain speech.

An operator can restore the prior preview setting and restart the server:

```sh
LECTURE_COPILOT_PREVIEW_BEAM_SIZE=5
```

Only 3 and 5 are accepted for preview. The setting is internal to the server, so
the classroom interface stays simple. The client neither downloads weights nor
uses a paid speech service. Live preview itself remains opt-in.

Each preview response now identifies its beam width. Translation and exact ASR
cache reuse retain that receipt. Both streamed stages must agree on it; the
browser rejects unknown or conflicting values. Older responses without the
field retain the historical beam-5 meaning. Formal raw transcript schemas and
stored canonical transcript hashes are unchanged.

## Public product principles

[Youdao's public real-time translation API](https://ai.youdao.com/DOCSIRMA/html/trans/api/ssyyfy/index.html)
distinguishes intermediate results from complete sentences.
[Google Research's streaming-recognition stability paper](https://research.google/pubs/analyzing-the-quality-and-stability-of-a-streaming-end-to-end-on-device-speech-recognizer/)
discusses revisions of partial hypotheses. These support separating responsive
provisional output from final output and treating revision stability as a metric.

Those documents do not disclose Youdao's internal decoder settings. Beam 3 is
our independently tested choice; no claim is made that Youdao uses it. No
proprietary code, protected endpoint, paid API or reverse-engineered binary is
part of this implementation.

## Real native evidence

The same pinned MIT 8.04 lecture 2 assets and server models from the preceding
retest were used. Fourteen fifteen-second windows span the first hour (210
seconds of unique audio). Each pair used identical weights, VAD, independent
windows and native temperature fallback; order alternated, warmups were
excluded, and only beam width changed. The initial exploration used the existing
paired runner with beam policy labels; the repeat uses the committed
`tools/benchmark_asr_beam.py`. Runtime versions are recorded in
`mit-804-lecture2-retest-20261017-environment.json`.

| Run | Beam 5 total / P95 | Beam 3 total / P95 | Total reduction |
| --- | --- | --- | --- |
| Exploration | 60.43 / 8.91 seconds | 49.52 / 5.64 seconds | 18.0% |
| Repeated tool run | 41.82 / 8.06 seconds | 38.19 / 4.44 seconds | 8.7% |

Both runs have 583 publisher-reference words. Beam 5 has 135 edits (23.16%
segmented WER); beam 3 has 131 edits (22.47%). Four fewer insertions all occur
in sequence 100; other selected windows have unchanged edit counts. Eight of
fourteen raw text hashes match per run, so raw outputs are not claimed identical.
No selected window has a higher edit count with beam 3 in these two runs.

This is repeated single-lecture evidence, not independent speaker coverage or
a confidence interval. Cue-midpoint segmented WER includes boundary effects;
the improvement in one window is not proof of better semantic recognition or
translation. These WERs are not directly comparable to the concatenated first
two-minute WER from the cadence report. Runtime noise is visible between runs.
Retain the rollback and collect independent-course evidence before treating the
choice as broadly validated.

## Actual preview TCP check

A separate native HTTP loopback ABBA check ran beam widths 5/3/3/5 on the
same first twelve seconds, followed by an aligned beam-3 run. Both staged
response receipts, source bindings and cleanup passed, including native word
agreement and a duplicate cache hit. The browser protocol harness validates
beam metadata, malformed values and stage conflicts.

| Run | Beam 5 warm fresh English mean | Beam 3 warm fresh English mean |
| --- | --- | --- |
| 1 | 2.13 seconds | 2.02 seconds |
| 2 | 2.01 seconds | 2.44 seconds |

Cold startup and the duplicate final window are excluded from those means.
A small probe test overlapped the first baseline cold startup only, before
the warm windows. The four paired raw frame hashes match in each run (out of
five frames, including the repeated last window).

These short preview timings do not show a consistent improvement. The beam-3
default is a reversible provisional search tradeoff based on the broader
selected-window compute/word-error evidence, not a validated end-to-end latency
gain. Do not multiply the selected ASR percentage by whole application latency.
The aligned duplicate's 0.006-second completion is cache reuse, not fresh
recognition. All numeric receipts are retained under
`mit-804-lecture2-beam-preview-*-20261017.json`.

Full regression: 1153 passed, 23 skipped. The 66-case browser protocol harness
runs through pytest; no real browser capture/TLS test is claimed.

See the subsequent [rolling-window tail-latency revision](preview_tail_latency_20261017.md)
for the first-pass alignment rule and more repeated native tests.

## Reproduction

With the already licensed media, canonical hour WAV and pinned server models:

```sh
PYTHONPATH=src python tools/benchmark_asr_beam.py \
  --audio /path/hour.wav --captions /path/captions.vtt \
  --caption-source benchmarks/public-caption-sources/mit-804-lecture2.json \
  --model /path/faster-whisper-small --output /path/new-beam-report.json
```

For the actual loopback TCP preview, use `tools/benchmark_preview_stream.py`
with `--beam-size 5` and `--beam-size 3` and separate output paths; keep
alignment/temperature flags identical. The probe pins these flags explicitly
rather than inheriting ambient settings, verifies both response receipts and
records first-English and completed-bilingual times.

No real browser/TLS capture-to-display latency, human Chinese-semantic quality,
Indian-accent acceptance or one-hour continuous endurance is inferred from
these tests.

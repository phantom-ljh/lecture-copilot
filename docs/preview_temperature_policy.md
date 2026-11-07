# Optional preview temperature policy

Preview has an operator-only candidate for reducing repeated native decoding:

```sh
LECTURE_COPILOT_ENABLE_PREVIEW_TEMPERATURE_ZERO=true
```

It is disabled by default. Restart the server after changing it. The separate preview worker passes `temperature=(0.0,)` to faster-whisper, disabling its higher-temperature fallback attempts. The separately configured preview beam width, VAD and independent windows remain unchanged by this flag. Preview now defaults to beam 3; formal transcription remains beam 5 (see [beam policy](balanced_preview_decoding.md)). Timestamp overrun recovery still permits one bounded alignment retry with the same temperature policy. Word agreement can be enabled independently; both options work together.

Formal transcription keeps native fallback and its existing defaults. Preview remains provisional, preserves raw text and source bindings, and never writes archive transcripts. No course context overwrites uncertain speech. No paid service or extra client model is introduced.

The preview response exposes `decoding_policy` as `native_fallback` or `temperature_zero`. Translation and exact ASR cache hits retain it. The browser accepts older responses without this field as native fallback, rejects unknown policies, and checks that both stream stages agree.

## Evidence and limits

The existing MIT 8.04 lecture 2 temperature comparison is recorded in
`benchmarks/public-caption-sources/mit-804-lecture2-temperature-summary.json`.
Two trials of the same 14 windows showed identical text hashes between policies and about 16–23% lower ASR processing time with temperature zero. These are repeated trials on a small shared sample, not independent courses, word-error acceptance, or browser end-to-end measurements.

The initial wiring used fixture tests. A fresh native retest on 2026-10-17 did not reproduce the earlier speedup: 42.50 versus 42.39 seconds over the same fourteen windows, with identical text. See [retest evidence](public_native_retest_20261017.md). Disabling fallback may reduce recognition quality on other accents, noise or difficult speech; keep this temperature candidate off.

## Paired staged timing

Run the existing native probe twice with identical audio, model directories, hardware and word-agreement setting; use different new output filenames:

```sh
.venv/bin/python tools/benchmark_preview_stream.py --audio /path/course.wav \
  --asr-model /path/whisper --translation-model /path/translation \
  --source-id course --output /path/native.json

.venv/bin/python tools/benchmark_preview_stream.py --audio /path/course.wav \
  --asr-model /path/whisper --translation-model /path/translation \
  --source-id course --temperature-zero --output /path/temperature-zero.json
```

The probe explicitly sets both experimental flags, verifies the reported policy on each result, and saves policy plus first-English-frame/completed-bilingual timings and transcript hashes. Its 12-second loopback sample is a smoke benchmark, not commercial latency or accuracy acceptance. Compare transcripts against independent references on broader material and include cold/warm runs, difficult speech and real browser transport before changing defaults.

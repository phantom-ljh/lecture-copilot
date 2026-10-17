"""Selected two-minute native cadence comparison; no model or media acquisition."""

import argparse
import hashlib
import json
import math
import time
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.caption_corpus import CaptionSource, parse_vtt
from lecture_copilot.asr.evaluation import read_model
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.translation.warm_service import WarmTranslationService


def distribution(values):
    values = sorted(values)
    return {
        "mean": sum(values) / len(values),
        "p50": values[math.ceil(len(values) * 0.5) - 1],
        "p95": values[math.ceil(len(values) * 0.95) - 1],
        "max": max(values),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Bounded 5s versus 15s exploration; production defaults unchanged."
    )
    for name in ("audio", "captions", "caption-source", "asr-model", "translation-model", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument('--cadences', type=int, nargs='+', choices=(5, 15), default=[5, 15])
    args = parser.parse_args()
    if len(args.cadences) > 2 or len(set(args.cadences)) != len(args.cadences):
        raise ValueError('one or two distinct cadences required')
    if args.output.exists():
        raise ValueError("new output required")
    source = read_model(args.caption_source, CaptionSource)
    with args.captions.open('rb') as stream:
        captions = stream.read(4 * 1024 * 1024 + 1)
    if (
        len(captions) > 4 * 1024 * 1024
        or hashlib.sha256(captions).hexdigest() != source.captions_sha256
    ):
        raise ValueError("caption source hash mismatch")
    reference = normalize(
        " ".join(c.text for c in parse_vtt(captions) if 0 <= (c.start + c.end) / 2 < 120)
    ).split()
    if not 1 <= len(reference) <= 2000 or parse_vtt(captions)[-1].end < 120:
        raise ValueError('bounded two-minute publisher reference required')
    with open_audio(args.audio) as audio:
        if audio.getnframes() < 120 * 16000:
            raise ValueError("at least two minutes required")
        pcm = audio.readframes(120 * 16000)
    asr = WarmTranscriptionService(args.asr_model, 180)
    translation = WarmTranslationService(args.translation_model, 60)
    trials = []
    started = time.monotonic()
    try:
        asr.transcribe("warmup.wav", wav_chunk(pcm[: 15 * 16000 * 2]), "en")
        translation.translate("Revenue increased from 100 to 120 dollars.")
        for trial, order in enumerate([args.cadences, list(reversed(args.cadences))], 1):
            for seconds in order:
                result = {
                    "trial": trial,
                    "chunk_seconds": seconds,
                    "audio_seconds": 120,
                    "items": [],
                }
                hyp = []
                finish = 0
                for offset in range(0, 120, seconds):
                    if time.monotonic() - started > 900:
                        raise ValueError("time budget")
                    block = wav_chunk(pcm[offset * 32000 : (offset + seconds) * 32000])
                    at = time.monotonic()
                    raw = asr.transcribe("cadence.wav", block, "en")
                    asr_time = time.monotonic() - at
                    at = time.monotonic()
                    translated = (
                        translation.translate(raw.raw_text) if raw.raw_text.strip() else None
                    )
                    translation_time = time.monotonic() - at
                    elapsed = asr_time + translation_time
                    arrival = offset + seconds
                    finish = max(finish, arrival) + elapsed
                    hyp.extend(normalize(raw.raw_text).split())
                    result["items"].append(
                        {
                            "sequence": offset // seconds,
                            "asr_seconds": asr_time,
                            "translation_seconds": translation_time,
                            "processing_seconds": elapsed,
                            "simulated_first_sample_wait": finish - offset,
                            "source_sha256": hashlib.sha256(block).hexdigest(),
                            "transcript_sha256": hashlib.sha256(raw.raw_text.encode()).hexdigest(),
                            "translated": translated is not None,
                            "source_binding_valid": translated is None
                            or translated.source_text == raw.raw_text,
                            "native_decode_timing": raw.decode_timing.model_dump()
                            if raw.decode_timing
                            else None,
                        }
                    )
                result["whole_window_word_errors"] = errors(reference, hyp).model_dump()
                result["hypothesis_words"] = len(hyp)
                result["hypothesis_sha256"] = hashlib.sha256(" ".join(hyp).encode()).hexdigest()
                for key in ("processing_seconds", "simulated_first_sample_wait"):
                    result[key] = distribution([i[key] for i in result["items"]])
                result["total_processing_seconds"] = sum(
                    i["processing_seconds"] for i in result["items"]
                )
                trials.append(result)
                print(f"trial {trial}, cadence {seconds}: completed", flush=True)
    finally:
        try:
            asr.close()
        finally:
            translation.close()
    report = {
        "schema_version": "1",
        "scope": "selected_short_cadence_native_comparison",
        "source_id": source.source_id,
        "asr_model_name": args.asr_model.name,
        "cadences_seconds": args.cadences,
        "captions_sha256": source.captions_sha256,
        "audio_offset_seconds": 0,
        "audio_seconds": 120,
        "audio_sha256": hashlib.sha256(wav_chunk(pcm)).hexdigest(),
        "trials": trials,
        "cleanup_completed": True,
        "warmups_excluded": True,
        "production_default_changed": False,
        "human_accuracy_verified": False,
        "translation_semantics_verified": False,
        "browser_network_latency_measured": False,
        "note": "Fixed operator-provided models and decoder settings, sequential services, two trials with reversed requested cadence order over the same first 120 seconds. Whole-window normalized publisher-caption WER, not per-chunk midpoint WER. First-sample wait includes chunk collection and simulated queue. Repeated same window is not independent speaker/video coverage or one-hour endurance.",
    }
    with args.output.open("x") as output:
        output.write(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(
        json.dumps(
            [
                {
                    k: r[k]
                    for k in [
                        "trial",
                        "chunk_seconds",
                        "whole_window_word_errors",
                        "processing_seconds",
                        "simulated_first_sample_wait",
                    ]
                }
                for r in trials
            ],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

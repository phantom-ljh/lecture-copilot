"""Paired native preview models on identical nonoverlapping English windows."""
import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.models import AudioSource
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.classroom_caption_reference import load


def run(pcm, models, reference_words):
    """Serial paired order; no overlapping text is counted twice in global WER."""
    if not pcm or len(pcm) % 32000 or len(pcm) > 300 * 32000:
        raise ValueError('one to 300 complete seconds of PCM16 required')
    if set(models) != {'baseline', 'candidate'} or not reference_words:
        raise ValueError('paired models and caption reference required')
    report = {'status': 'incomplete', 'items': [], 'models': {},
              'source_pcm_sha256': hashlib.sha256(pcm).hexdigest(),
              'source_samples': len(pcm) // 2,
              'scope': 'native_paired_nonoverlapping_preview_windows_not_live_cadence',
              'preview_window_seconds': 9, 'beam_size': 3, 'cpu_threads': 2,
              'short_text_decode': True, 'rolling_alignment_first': True,
              'reference_used_as_decoding_hints': False,
              'translation_quality_measured': False, 'wall_clock_paced': False,
              'personally_audio_reviewed': False}
    hypotheses = {name: [] for name in models}
    with tempfile.TemporaryDirectory(prefix='preview-models-') as directory:
        path = Path(directory) / 'preview.wav'
        # Exclude equal warm-start work from all reported request timings and scores.
        content = wav_chunk(pcm[:9 * 32000])
        path.write_bytes(content)
        source = AudioSource(filename='preview.wav', size_bytes=len(content),
                             sha256=hashlib.sha256(content).hexdigest())
        for name, provider in models.items():
            at = time.monotonic()
            provider.warmup()
            provider.transcribe(path, source, min(9, len(pcm) // 32000), 'en')
            report['models'][name] = {'weights_sha256': provider.model_sha256,
                                     'temperature_zero': provider.temperature_zero,
                                     'warmup_seconds_excluded': time.monotonic() - at}
        for sequence, left in enumerate(range(0, len(pcm), 9 * 32000)):
            content = wav_chunk(pcm[left:left + 9 * 32000])
            path.write_bytes(content)
            source = AudioSource(filename='preview.wav', size_bytes=len(content),
                                 sha256=hashlib.sha256(content).hexdigest())
            duration = min(9, (len(pcm) - left) // 32000)
            order = list(models) if sequence % 2 == 0 else list(reversed(models))
            for name in order:
                at = time.monotonic()
                result = models[name].transcribe(path, source, duration, 'en',
                    preview_start_sample=left // 2 if left and duration == 9 else None)
                item = {'model': name, 'sequence': sequence,
                        'start_sample': left // 2, 'sample_count': duration * 16000,
                        'source_sha256': source.sha256,
                        'wall_seconds': time.monotonic() - at,
                        'native_seconds': result.inference_seconds,
                        'decode_timing': result.decode_timing.model_dump(),
                        'transcript_sha256': hashlib.sha256(result.raw_text.encode()).hexdigest()}
                report['items'].append(item)
                hypotheses[name].extend(normalize(result.raw_text).split())
                print(json.dumps(item), flush=True)
    for name in models:
        items = [x for x in report['items'] if x['model'] == name]
        report['models'][name].update(
            publisher_caption_global_wer=errors(reference_words, hypotheses[name]).model_dump(),
            native_total_seconds=sum(x['native_seconds'] for x in items),
            native_max_seconds=max(x['native_seconds'] for x in items))
    report['status'] = 'completed'
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'captions', 'caption-source', 'baseline', 'candidate', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--seconds', type=int, choices=(60, 120, 300), default=60)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--candidate-temperature-zero', action='store_true')
    parser.add_argument('--baseline-temperature-zero', action='store_true')
    parser.add_argument('--candidate-first', action='store_true',
                        help='Reverse paired order for a repeated trial; retain role labels')
    args = parser.parse_args()
    if args.output.exists() or not 0 <= args.offset <= 3600 - args.seconds:
        raise ValueError('new output and bounded first-hour excerpt required')
    reference = load(args.captions, args.caption_source, args.seconds * 16000, 15, args.offset)
    with open_audio(args.audio) as audio:
        if audio.getnframes() < (args.offset + args.seconds) * 16000:
            raise ValueError('audio does not cover requested interval')
        audio.setpos(args.offset * 16000)
        pcm = audio.readframes(args.seconds * 16000)
    policies = {'baseline': args.baseline_temperature_zero,
                'candidate': args.candidate_temperature_zero}
    models = {name: FasterWhisperProvider(getattr(args, name), beam_size=3,
              short_text_decode=True, preview_alignment_first=True,
              temperature_zero=policies[name])
              for name in (('candidate', 'baseline') if args.candidate_first
                           else ('baseline', 'candidate'))}
    if (models['baseline'].model_sha256 == models['candidate'].model_sha256
            and policies['baseline'] == policies['candidate']):
        raise ValueError('distinct model weights or decoding policies required')
    report = run(pcm, models, [w for words in reference.references for w in words])
    report.update(caption_source=reference.source, offset_seconds=args.offset,
                  candidate_first=args.candidate_first,
                  measurement_harness_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    with args.output.open('x') as output:
        json.dump(report, output, indent=2)
        output.write('\n')
    print(json.dumps(report['models']), flush=True)


if __name__ == '__main__':
    main()

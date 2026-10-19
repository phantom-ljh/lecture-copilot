"""Bounded native CPU decoding comparison; no downloads or reference-derived hints."""
import argparse
import hashlib
import json
import platform
import time
import wave
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.models import AudioSource
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.classroom_benchmark import wav_chunk
from lecture_copilot.classroom_caption_reference import load

PROFILES = (
    ('timestamp_beam5', False, 5, False),
    ('text_beam5', True, 5, False),
    ('text_beam3', True, 3, False),
    ('aligned_beam5', False, 5, True),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'asr-model', 'captions', 'caption-source', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--seconds', type=int, choices=(60, 120, 300), default=60)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--profiles', nargs='+', choices=[p[0] for p in PROFILES],
                        default=[p[0] for p in PROFILES])
    args = parser.parse_args()
    profiles = tuple(p for p in PROFILES if p[0] in args.profiles)
    if args.output.exists() or not 0 <= args.offset <= 3600 - args.seconds:
        raise ValueError('new output and bounded first-hour excerpt required')
    with wave.open(str(args.audio)) as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate(), audio.getcomptype()) != (1, 2, 16000, 'NONE'):
            raise ValueError('mono 16 kHz PCM16 required')
        if audio.getnframes() < (args.offset + args.seconds) * 16000:
            raise ValueError('source does not cover requested interval')
        audio.setpos(args.offset * 16000)
        pcm = audio.readframes(args.seconds * 16000)
    reference = load(args.captions, args.caption_source, args.seconds * 16000, 15, args.offset)
    report = {'scope': 'native_interleaved_short_english_profiles_not_wall_clock',
        'status': 'incomplete', 'python': platform.python_version(),
        'source_seconds': args.seconds, 'offset_seconds': args.offset,
        'source_pcm_sha256': hashlib.sha256(pcm).hexdigest(),
        'caption_source': reference.source, 'items': [],
        'browser_or_network_measured': False, 'translation_quality_measured': False,
        'reference_used_as_decoding_hints': False, 'wall_clock_paced': False}
    report['measurement_harness_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    hypotheses = {p[0]: {} for p in profiles}
    # The same immutable model is reused serially. No decoder/context survives a call.
    started = time.monotonic()
    try:
        provider = FasterWhisperProvider(args.asr_model)
        report['model_sha256'] = provider.model_sha256
        report['load_seconds'] = time.monotonic() - started
        import tempfile
        with tempfile.TemporaryDirectory(prefix='asr-profile-') as directory:
            audio_path = Path(directory) / 'chunk.wav'
            # Equal warm start: real first-window decode is explicitly excluded from scores.
            audio_path.write_bytes(wav_chunk(pcm[:480000]))
            source = AudioSource(filename='chunk.wav', size_bytes=audio_path.stat().st_size,
                                sha256=hashlib.sha256(audio_path.read_bytes()).hexdigest())
            at = time.monotonic()
            provider.transcribe(audio_path, source, 15, 'en')
            report['warmup_seconds'] = time.monotonic() - at
            for index in range(args.seconds // 15):
                content = wav_chunk(pcm[index * 480000:(index + 1) * 480000])
                audio_path.write_bytes(content)
                source = AudioSource(filename='chunk.wav', size_bytes=len(content),
                                     sha256=hashlib.sha256(content).hexdigest())
                order = profiles if index % 2 == 0 else tuple(reversed(profiles))
                for name, text, beam, aligned in order:
                    provider.short_text_decode = text
                    provider.beam_size = beam
                    provider.include_words = aligned
                    at = time.monotonic()
                    result = provider.transcribe(audio_path, source, 15, 'en')
                    item = {'profile': name, 'sequence': index,
                        'source_sha256': source.sha256, 'wall_seconds': time.monotonic() - at,
                        'native_seconds': result.inference_seconds,
                        'decode_timing': result.decode_timing.model_dump(),
                        'transcript_sha256': hashlib.sha256(result.raw_text.encode()).hexdigest()}
                    hypotheses[name][index] = normalize(result.raw_text).split()
                    report['items'].append(item)
                    print(json.dumps(item), flush=True)
        ref = [w for words in reference.references for w in words]
        report['profiles'] = {}
        for name, *_ in profiles:
            items = [x for x in report['items'] if x['profile'] == name]
            report['profiles'][name] = {
                'publisher_caption_global_wer': errors(ref, [w for i in range(args.seconds // 15)
                    for w in hypotheses[name][i]]).model_dump(),
                'native_total_seconds': sum(x['native_seconds'] for x in items),
                'native_max_seconds': max(x['native_seconds'] for x in items),
                'alignment_retries': sum(x['decode_timing']['alignment_retry_seconds'] is not None for x in items)}
        report['status'] = 'completed'
    except Exception as error:  # noqa: BLE001 - persist a failed native run with a redacted error type.
        report.update(status='failed', error_type=type(error).__name__)
    report['elapsed_seconds'] = time.monotonic() - started
    with args.output.open('x') as output:
        json.dump(report, output, indent=2); output.write('\n')
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

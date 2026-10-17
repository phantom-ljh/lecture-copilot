"""Evaluate upstream text-token decoding without changing production defaults."""
import argparse
import hashlib
import json
from contextlib import ExitStack
from functools import partial
from pathlib import Path

from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.asr_alignment_benchmark import selection
from lecture_copilot.classroom_benchmark import open_audio
from lecture_copilot.classroom_caption_reference import load

from tools.benchmark_asr_temperature import run
from tools.benchmark_encoder_reuse import AuditService, add_audit


def policy_worker(connection, model_path, *, text_only, beam, vad_policy='native'):
    serve_worker(connection, model_path, partial(FasterWhisperProvider,
        short_text_decode=text_only, beam_size=beam, short_vad_policy=vad_policy))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'captions', 'caption-source', 'model', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sequences', default='0,1,2,3,4,5,6,7')
    parser.add_argument('--beam-size', type=int, choices=(3, 5), default=5)
    parser.add_argument('--compare-vad', action='store_true',
                        help='Keep text decoding in both policies; compare VAD thresholds 0.5/0.35')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('new output required')
    with (args.model / 'model.bin').open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    policies = ('native_vad', 'retain_quiet_vad') if args.compare_vad else ('timestamped', 'text_only')
    with open_audio(args.audio) as audio, ExitStack() as stack:
        reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
        with args.audio.open('rb') as stream:
            reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        sequences = selection(args.sequences, len(reference.items))
        services = {}
        for policy in policies:
            service = WarmTranscriptionService(args.model, 180, worker_target=partial(
                policy_worker, text_only=args.compare_vad or policy == 'text_only',
                beam=args.beam_size, vad_policy='retain_quiet' if policy == 'retain_quiet_vad' else 'native'))
            stack.callback(service.close)
            services[policy] = AuditService(service)
        report = run(audio, reference, sequences, services, policies=policies,
            scope='selected_native_vad_comparison' if args.compare_vad else 'selected_native_short_text_comparison',
            note='Identical weights, CPU int8, two threads, native temperature fallback '
                 'and request-scoped retry encoder reuse. '
                 + ('Text-token decode in both arms; only VAD threshold differs (0.5/0.35). '
                    if args.compare_vad else 'VAD unchanged; only without_timestamps differs. ') +
                 'Alternating paired order, warmups excluded. Native ASR wall time, not '
                 'capture, translation or network latency. Text-only segment times are coarse '
                 'native spans, not word alignment. Production default remains disabled.')
        add_audit(report, services, reference, policies=policies)
    report['model'] = {'name': args.model.name, 'weights_sha256': digest}
    report['beam_size'] = args.beam_size
    report['cleanup_completed'] = True
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print(json.dumps(report.get('summary')), flush=True)
    print(json.dumps(report.get('contiguous_caption_scores')), flush=True)
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

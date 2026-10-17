"""Paired native beam-width probe; fixed weights and no paid inference."""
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

# Both script execution and importlib-based tests must resolve the adjacent tool.
try:
    from tools.benchmark_asr_temperature import run
except ModuleNotFoundError:
    from benchmark_asr_temperature import run


def beam3_worker(connection, path):
    serve_worker(connection, path, partial(FasterWhisperProvider, beam_size=3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('audio', 'captions', 'caption-source', 'model', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--sequences', default='0,12,20,40,60,80,100,120,140,160,180,200,220,239')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('new output required')
    with open_audio(args.audio) as audio:
        reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
        with args.audio.open('rb') as stream:
            reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        chosen = selection(args.sequences, len(reference.items))
        with ExitStack() as stack:
            services = {'beam5': WarmTranscriptionService(args.model, 180),
                'beam3': WarmTranscriptionService(args.model, 180, worker_target=beam3_worker)}
            for service in services.values():
                stack.callback(service.close)
            report = run(audio, reference, chosen, services, policies=('beam5', 'beam3'),
                scope='selected_beam_width_comparison',
                note='Identical weights, native temperature fallback, VAD and independent windows. '
                     'Beam5 versus beam3, alternating paired order. Warmups excluded. '
                     'Cue-midpoint segmented WER includes boundary effects. Not browser latency '
                     'or a confidence interval; production defaults are not changed by this tool.')
        report['cleanup_completed'] = True
    with args.output.open('x') as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write('\n')
    print(json.dumps(report.get('summary')), flush=True)
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

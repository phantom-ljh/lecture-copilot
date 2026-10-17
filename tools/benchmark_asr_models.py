"""Paired local ASR model comparison on bounded publisher-caption windows."""
import argparse
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path

from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr_alignment_benchmark import selection
from lecture_copilot.classroom_benchmark import open_audio
from lecture_copilot.classroom_caption_reference import load

try:
    from tools.benchmark_asr_temperature import run
except ModuleNotFoundError:
    from benchmark_asr_temperature import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'captions', 'caption-source', 'baseline', 'candidate', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sequences', default='4,5,40,41,80,81,120,121,160,161,200,201')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('new output required')
    policies = ('baseline', 'candidate')
    identities = {}
    for policy in policies:
        path = getattr(args, policy)
        with (path/'model.bin').open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        identities[policy] = {'model_name': path.name, 'weights_sha256': digest}
    if identities['baseline']['weights_sha256'] == identities['candidate']['weights_sha256']:
        raise ValueError('distinct model weights required')
    with open_audio(args.audio) as audio, ExitStack() as stack:
        reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
        services = {name: WarmTranscriptionService(getattr(args, name), 180) for name in policies}
        for service in services.values():
            stack.callback(service.close)
        report = run(audio, reference, selection(args.sequences, len(reference.items)), services,
            policies=policies, scope='selected_native_model_comparison',
            note='Same CPU int8, two threads, beam5, VAD and native temperature fallback. '
                 'Alternating paired order, warmups excluded. Publisher-caption segmented WER '
                 'includes cue boundary effects; not human accuracy or browser latency.')
        report['models'] = identities
    report['cleanup_completed'] = True
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report.get('summary')), flush=True)
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

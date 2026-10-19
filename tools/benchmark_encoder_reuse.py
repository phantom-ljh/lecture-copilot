"""Paired same-weight comparison of request-scoped encoder reuse on MIT windows."""
import argparse
import hashlib
import json
from contextlib import ExitStack
from functools import partial
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.asr_alignment_benchmark import selection
from lecture_copilot.classroom_benchmark import open_audio
from lecture_copilot.classroom_caption_reference import load

try:
    from tools.benchmark_asr_temperature import run
except ModuleNotFoundError:
    from benchmark_asr_temperature import run


def original_worker(connection, model_path):
    serve_worker(connection, model_path,
                 partial(FasterWhisperProvider, reuse_retry_encoder=False))


class AuditService:
    """Keep scoring tokens in memory only, exporting counts and output hashes."""
    def __init__(self, service):
        self.service, self.attempts = service, 0
        self.words, self.segment_hashes = {}, {}

    def transcribe(self, filename, content, language):
        index = self.attempts
        if filename == 'paired.wav':
            self.attempts += 1
        result = self.service.transcribe(filename, content, language)
        if filename == 'paired.wav':
            self.words[index] = normalize(result.raw_text).split()
            segments = [segment.model_dump() for segment in result.segments]
            self.segment_hashes[index] = hashlib.sha256(
                json.dumps(segments, sort_keys=True).encode()).hexdigest()
        return result


def add_audit(report, services, reference, *, policies=('original', 'reuse')):
    for index, item in enumerate(report['items']):
        for policy in policies:
            if index in services[policy].segment_hashes:
                item[policy]['segments_sha256'] = services[policy].segment_hashes[index]
    paired = [item for item in report['items']
              if all(item[p]['status'] == 'completed' for p in policies)]
    report['paired_identical_segments'] = sum(
        item[policies[0]]['segments_sha256'] == item[policies[1]]['segments_sha256']
        for item in paired)
    sequences = report['sequences']
    if (report['status'] == 'completed' and len(paired) == len(sequences)
            and sequences == list(range(sequences[0], sequences[-1] + 1))):
        expected = [word for seq in sequences for word in reference.references[seq]]
        report['contiguous_caption_scores'] = {}
        for policy in policies:
            predicted = [word for i in range(len(sequences)) for word in services[policy].words[i]]
            counts = errors(expected, predicted).model_dump()
            report['contiguous_caption_scores'][policy] = {
                'counts': counts,
                'word_error_rate': sum(counts[k] for k in
                    ('substitutions', 'deletions', 'insertions')) / counts['reference_units']
                    if counts['reference_units'] else None,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'captions', 'caption-source', 'model', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sequences', default='4,5,40,41,80,81,120,121,160,161,200,201')
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('new output required')
    with (args.model / 'model.bin').open('rb') as stream:
        model_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    policies = ('original', 'reuse')
    with open_audio(args.audio) as audio, ExitStack() as stack:
        reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
        with args.audio.open('rb') as stream:
            reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        services = {
            'original': WarmTranscriptionService(args.model, 180, worker_target=original_worker),
            'reuse': WarmTranscriptionService(args.model, 180),
        }
        for service in services.values():
            stack.callback(service.close)
        services = {name: AuditService(service) for name, service in services.items()}
        report = run(audio, reference, selection(args.sequences, len(reference.items)), services,
            policies=policies, scope='selected_native_encoder_reuse_comparison',
            note='Identical weights, beam5, CPU int8 two threads, VAD, native temperature '
                 'fallback and timestamp recovery. Only encoder reuse differs. Alternating '
                 'paired order; warmups excluded. Caption WER includes cue boundary errors. '
                 'Wall-clock ASR service wait, not browser or translation latency.')
        add_audit(report, services, reference)
    paired = [item for item in report['items']
              if all(item[p]['status'] == 'completed' for p in policies)]
    report['paired_identical_transcripts'] = sum(
        item['original']['transcript_sha256'] == item['reuse']['transcript_sha256']
        for item in paired)
    report['model'] = {'name': args.model.name, 'weights_sha256': model_sha}
    report['cleanup_completed'] = True
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print(json.dumps(report.get('summary')), flush=True)
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

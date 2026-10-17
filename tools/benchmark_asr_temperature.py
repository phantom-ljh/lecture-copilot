"""Paired exploration only; never changes production ASR decoding policy."""
import argparse
import hashlib
import json
import math
import time
from contextlib import ExitStack
from pathlib import Path

from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.asr_alignment_benchmark import selection
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.classroom_caption_reference import load

POLICIES = ('default_fallback', 'temperature_zero')


class TemperatureZeroProvider(FasterWhisperProvider):
    def __init__(self, model_path):
        super().__init__(model_path, temperature_zero=True)


def zero_worker(connection, model_path):
    serve_worker(connection, model_path, TemperatureZeroProvider)


def aggregate(items, policy_names=POLICIES):
    paired = [item for item in items if all(item[p]['status'] == 'completed' for p in policy_names)]
    policies = {}
    for policy in policy_names:
        samples = [item[policy] for item in paired]
        counts = {k: sum(item['errors'][k] for item in samples)
                  for k in ('reference_units', 'substitutions', 'deletions', 'insertions')}
        latency = sorted(item['service_seconds'] for item in samples)
        policies[policy] = {
            'counts': counts,
            'segmented_word_error_rate': sum(counts[k] for k in
                ('substitutions', 'deletions', 'insertions')) / counts['reference_units']
                if counts['reference_units'] else None,
            'total_seconds': sum(latency),
            'p95_seconds': latency[math.ceil(len(latency) * .95) - 1] if latency else None,
            'max_seconds': max(latency, default=None),
            'over_fifteen_seconds': sum(value > 15 for value in latency),
        }
    return {'paired_completed': len(paired), 'excluded': len(items) - len(paired),
            'policies': policies, 'production_policy_changed': False}


def run(audio, reference, sequences, services, *, clock=time.monotonic, budget=900,
        policies=POLICIES, scope="selected_temperature_policy_comparison", note=None):
    if (not isinstance(policies, tuple) or len(policies) != 2
            or any(not isinstance(p, str) or not p for p in policies) or len(set(policies)) != 2):
        raise ValueError('two distinct policy names required')
    if (set(services) != set(policies) or type(budget) not in (int, float)
            or not math.isfinite(budget) or not 0 < budget <= 1800):
        raise ValueError('bounded service policy comparison required')
    if (not 1 <= len(sequences) <= 16 or len(set(sequences)) != len(sequences)
            or any(type(s) is not int or not 0 <= s < len(reference.items) for s in sequences)):
        raise ValueError('select distinct existing fifteen-second windows')
    report = {'scope': scope, 'status': 'completed',
        'sequences': sequences, 'caption_source': reference.source, 'items': [],
        'human_accuracy_verified': False, 'translation_tested': False,
        'production_policy_changed': False, 'cleanup_completed': False,
        'warmup_calls': 0, 'warmup_seconds': {},
        'note': 'Identical weights, beam=5, VAD and timestamp recovery. Alternating paired order. '
                'Native wall-clock service waits, not browser/network timing. '
                'Default can sample at higher temperatures; one pass is not a confidence interval.'}
    if note is not None:
        report["note"] = note
    started = clock()

    def data(sequence):
        audio.setpos(sequence * 15 * 16000)
        frames = reference.items[sequence]['sample_count']
        block = audio.readframes(frames)
        if len(block) != frames * 2:
            raise ValueError('truncated selected audio')
        return wav_chunk(block)

    for policy in policies:
        if clock() - started >= budget:
            report['status'] = 'budget_exhausted'
            return report
        at = clock()
        try:
            services[policy].transcribe('warmup.wav', data(sequences[0]), 'en')
        except Exception:  # noqa: BLE001 - preserve a text-free failure report.
            report['status'] = 'warmup_failed'
            report['failed_warmup_policy'] = policy
            report['summary'] = aggregate([], policies)
            return report
        report['warmup_calls'] += 1
        report['warmup_seconds'][policy] = clock() - at
    for index, sequence in enumerate(sequences):
        item = {'sequence': sequence, **{p: {'status': 'not_attempted'} for p in policies}}
        report['items'].append(item)
        content = data(sequence)
        order = policies if index % 2 == 0 else policies[::-1]
        for policy in order:
            if clock() - started >= budget:
                report['status'] = 'budget_exhausted'
                report['summary'] = aggregate(report['items'], policies)
                return report
            sample, at = item[policy], clock()
            try:
                result = services[policy].transcribe('paired.wav', content, 'en')
                # Service owns source validation; scoring never supplies caption hints.
                sample.update(status='completed', errors=errors(
                    reference.references[sequence], normalize(result.raw_text).split()).model_dump(),
                    transcript_sha256=hashlib.sha256(result.raw_text.encode()).hexdigest(),
                    native_decode_timing=result.decode_timing.model_dump()
                    if result.decode_timing else None)
            except Exception:  # noqa: BLE001 - safe labels, no transcript or private diagnostics.
                sample['status'] = 'failed'
                report['status'] = 'failed'
            sample['service_seconds'] = clock() - at
        print(f'paired {index + 1}/{len(sequences)}', flush=True)
    report['summary'] = aggregate(report['items'], policies)
    report['elapsed_seconds'] = clock() - started
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('audio', 'captions', 'caption-source', 'model', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--sequences', default='0,12,20,40,60,80,100,120,140,160,180,200,220,239')
    args = parser.parse_args()
    with args.output.open('x') as output, open_audio(args.audio) as audio:
        reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
        with args.audio.open('rb') as stream:
            reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        sequences = selection(args.sequences, len(reference.items))
        with ExitStack() as stack:
            services = {p: WarmTranscriptionService(args.model, 180,
                **({'worker_target': zero_worker} if p == 'temperature_zero' else {})) for p in POLICIES}
            for service in services.values():
                stack.callback(service.close)
            report = run(audio, reference, sequences, services)
        report['cleanup_completed'] = True
        json.dump(report, output, indent=2, allow_nan=False)
        output.write('\n')
    return int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

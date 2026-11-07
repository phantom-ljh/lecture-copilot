"""Bounded, text-free paired evaluation of short-audio word alignment policies."""
import argparse
import hashlib
import json
import math
import time
from contextlib import ExitStack
from pathlib import Path

from lecture_copilot.asr.audio import ASRTimeout, inspect_audio
from lecture_copilot.asr.benchmark import errors, normalize
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.classroom_benchmark import open_audio, wav_chunk
from lecture_copilot.classroom_caption_reference import load

POLICIES = ('retry', 'short_first_alignment')
DEFAULT_SEQUENCES = '0,12,24,55,80,100,103,120,133,156,180,207,239'


class ShortAlignedProvider(FasterWhisperProvider):
    def __init__(self, model_path):
        super().__init__(model_path, short_first_alignment=True)


def aligned_worker(connection, model_path):
    serve_worker(connection, model_path, ShortAlignedProvider)


def factory(policy, model, timeout):
    options = {'worker_target': aligned_worker} if policy == POLICIES[1] else {}
    return WarmTranscriptionService(model, timeout, **options)


def selection(text, count):
    sequences = [int(s) for s in text.split(',')]
    if (not 1 <= len(sequences) <= 16 or len(set(sequences)) != len(sequences)
            or any(not 0 <= s < count for s in sequences)):
        raise ValueError('select 1–16 distinct existing fifteen-second windows')
    return sequences


def aggregate(items):
    pairs = [i for i in items if all(i[p]['status'] == 'completed' for p in POLICIES)]
    summaries = {}
    for policy in POLICIES:
        samples = [i[policy] for i in pairs]
        counts = {k: sum(i['errors'][k] for i in samples)
                  for k in ('reference_units', 'substitutions', 'deletions', 'insertions')}
        service = sorted(i['service_seconds'] for i in samples)
        summaries[policy] = {'counts': counts,
            'segmented_word_error_rate': sum(counts[k] for k in
                ('substitutions', 'deletions', 'insertions')) / counts['reference_units']
                if counts['reference_units'] else None,
            'service_total_seconds': sum(service),
            'service_p95_seconds': service[math.ceil(len(service) * .95) - 1] if service else None,
            'timestamp_recoveries': sum(i['timestamp_recovery_used'] for i in samples)}
    baseline = summaries[POLICIES[0]]['service_total_seconds']
    return {'paired_completed_windows': len(pairs), 'excluded_windows': len(items) - len(pairs),
        'policies': summaries, 'candidate_over_baseline_service_ratio':
            summaries[POLICIES[1]]['service_total_seconds'] / baseline if baseline else None,
        'promotion_approved': False,
        'note': 'Only matched completed windows; failures and unattempted windows remain in items. Selected windows are not a representative whole lecture.'}


def run(audio, reference, sequences, services, *, budget_seconds=900,
        clock=time.monotonic, progress=None):
    if (set(services) != set(POLICIES) or not math.isfinite(budget_seconds)
            or not 0 < budget_seconds <= 1800):
        raise ValueError('bounded services and time budget required')
    if (not sequences or len(sequences) > 16 or len(set(sequences)) != len(sequences)
            or any(type(s) is not int or not 0 <= s < len(reference.items) for s in sequences)):
        raise ValueError('invalid selected windows')
    report = {'schema_version': '1', 'status': 'completed', 'scope': 'selected_short_audio_paired_comparison',
        'caption_source': reference.source, 'sequences': sequences, 'chunk_seconds': 15,
        'warmup_calls': 0, 'warmup_seconds': {}, 'items': [], 'cleanup_completed': False,
        'wall_clock_endurance_verified': False, 'human_accuracy_verified': False,
        'translation_tested': False, 'production_policy_changed': False,
        'note': 'Two warmups excluded from comparison. Alternating order, one serialized worker per policy; captions only score returned speech. No transcript text exported.'}
    started = clock()

    def chunk(sequence):
        audio.setpos(sequence * 15 * 16000)
        samples = reference.items[sequence]['sample_count']
        pcm = audio.readframes(samples)
        if len(pcm) != samples * 2:
            raise ValueError('truncated selected audio')
        return samples, wav_chunk(pcm)

    def checked(service, sequence, samples, data):
        filename = f'alignment-{sequence:03d}.wav'
        result = service.transcribe(filename, data, 'en')
        source, _ = inspect_audio(filename, data)
        if (result.source != source or result.duration_seconds != samples / 16000
                or result.language != 'en' or result.course is not None
                or result.decoding_hints is not None):
            raise ValueError('unexpected ASR provenance')
        return result

    try:
        samples, data = chunk(sequences[0])
        for policy in POLICIES:
            if clock() - started >= budget_seconds:
                report['status'] = 'budget_exhausted'
                return report
            before = clock()
            checked(services[policy], sequences[0], samples, data)
            report['warmup_seconds'][policy] = clock() - before
            report['warmup_calls'] += 1
        for index, sequence in enumerate(sequences):
            samples, data = chunk(sequence)
            item = {'sequence': sequence, 'audio_seconds': samples / 16000,
                'audio_sha256': hashlib.sha256(data).hexdigest(),
                'hypothesis_changed': None, **{p: {'status': 'not_attempted'} for p in POLICIES}}
            report['items'].append(item)
            hypotheses = {}
            order = POLICIES if index % 2 == 0 else POLICIES[::-1]
            item['execution_order'] = list(order)
            for policy in order:
                if clock() - started >= budget_seconds:
                    report['status'] = 'budget_exhausted'
                    break
                before = clock()
                measured = item[policy]
                try:
                    result = checked(services[policy], sequence, samples, data)
                    measured['service_seconds'] = clock() - before
                    measured['inference_seconds'] = result.inference_seconds
                    measured['timestamp_recovery_used'] = result.timestamp_recovery is not None
                    timing = result.decode_timing
                    if timing is not None:
                        if timing.first_pass_word_alignment != (policy == POLICIES[1]):
                            raise ValueError('unexpected native policy')
                        measured['decode_timing'] = timing.model_dump()
                    measured['errors'] = errors(reference.references[sequence],
                        normalize(result.raw_text).split()).model_dump()
                    hypotheses[policy] = result.raw_text
                    measured['status'] = 'completed'
                except KeyboardInterrupt:
                    measured['status'] = 'interrupted'
                    raise
                except Exception as exc:  # noqa: BLE001 - no private native diagnostics.
                    measured['status'] = 'timeout' if isinstance(exc, ASRTimeout) else 'failed'
                    measured['service_seconds'] = clock() - before
                    report['status'] = 'partial'
            if len(hypotheses) == 2:
                item['hypothesis_changed'] = hypotheses[POLICIES[0]] != hypotheses[POLICIES[1]]
            if progress:
                progress(sequence)
            if report['status'] == 'budget_exhausted':
                break
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
    except Exception:  # noqa: BLE001 - warmup/construction diagnostics remain private.
        report['status'] = 'failed'
    finally:
        report['elapsed_seconds'] = clock() - started
        report['comparison'] = aggregate(report['items'])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description='短音频词级对齐配对测试；不改变软件默认识别。')
    for name in ('audio', 'model', 'captions', 'caption-source', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--sequences', default=DEFAULT_SEQUENCES)
    parser.add_argument('--timeout', type=int, default=90)
    parser.add_argument('--budget-seconds', type=int, default=900)
    args = parser.parse_args(argv)
    if not 1 <= args.timeout <= 180 or not 1 <= args.budget_seconds <= 1800:
        return 2
    try:
        with open_audio(args.audio) as audio:
            reference = load(args.captions, args.caption_source, audio.getnframes(), 15)
            sequences = selection(args.sequences, len(reference.items))
            with args.audio.open('rb') as stream:
                reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
            # An explicit file destination is exclusive; never overwrite an earlier experiment.
            with args.output.open('x', encoding='utf-8') as output:
                report = {'status': 'failed', 'cleanup_completed': False}
                try:
                    with ExitStack() as stack:
                        services = {}
                        for policy in POLICIES:
                            services[policy] = factory(policy, args.model, args.timeout)
                            stack.callback(services[policy].close)
                        report = run(audio, reference, sequences, services,
                            budget_seconds=args.budget_seconds,
                            progress=lambda s: print(f'配对完成：{s}', flush=True))
                    report['cleanup_completed'] = True
                except KeyboardInterrupt:
                    report['status'] = 'interrupted'
                except Exception:  # noqa: BLE001 - includes bounded worker cleanup.
                    report['status'] = 'failed'
                json.dump(report, output, ensure_ascii=False, allow_nan=False, indent=2)
                output.write('\n')
        print(json.dumps({'status': report['status'], 'report_saved': True}))
        return 0 if report['status'] == 'completed' else 1
    except (OSError, ValueError):
        print('{"status":"invalid_input","report_saved":false}')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

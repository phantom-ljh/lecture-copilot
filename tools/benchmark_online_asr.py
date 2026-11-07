"""Operator-only native incremental ASR replay; existing local assets, no downloads."""
import argparse
import hashlib
import itertools
import json
import math
import time
import wave
from pathlib import Path
from uuid import uuid4

from lecture_copilot.asr.online import ZERO_CHAIN, Packet
from lecture_copilot.asr.online_model import load_model_manifest
from lecture_copilot.asr.online_service import OnlineProcess


def distribution(values):
    values = sorted(values)
    return {'count': len(values), 'mean': sum(values) / len(values) if values else None,
            'p95': values[math.ceil(len(values) * .95) - 1] if values else None,
            'max': values[-1] if values else None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audio', 'manifest', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--seconds', type=int, choices=(15, 60, 120, 300), default=300)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--packet-ms', type=int, choices=(100, 200, 500, 1000), default=200)
    parser.add_argument('--captions', type=Path)
    parser.add_argument('--caption-source', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--wall-clock', action='store_true')
    mode.add_argument('--accelerated', action='store_true')
    args = parser.parse_args()
    if args.output.exists(): raise ValueError('new report path required')
    if not 0 <= args.offset <= 3600 - args.seconds:
        raise ValueError('bounded source excerpt required')
    if (args.captions is None) != (args.caption_source is None):
        raise ValueError('both publisher captions and source manifest required')
    with wave.open(str(args.audio), 'rb') as audio:
        if (audio.getnchannels() != 1 or audio.getsampwidth() != 2 or audio.getframerate() != 16000
                or audio.getcomptype() != 'NONE' or audio.getnframes() < (args.offset + args.seconds) * 16000):
            raise ValueError('source must cover requested mono 16 kHz PCM16 excerpt')
    with args.audio.open('rb') as stream:
        audio_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    reference = None
    if args.captions is not None:
        from lecture_copilot.classroom_caption_reference import load
        reference = load(args.captions, args.caption_source, args.seconds * 16000, 15, args.offset)
        if sum(map(len, reference.references)) > 1800:
            raise ValueError('reference scoring budget exceeded')
    report = {'schema_version': '1', 'status': 'incomplete',
        'scope': 'native_incremental_asr_ipc_wall_clock' if args.wall_clock else 'native_incremental_asr_ipc_accelerated',
        'native_inference_completed': False, 'wall_clock_paced': args.wall_clock,
        'audio_sha256': audio_sha, 'audio_offset_seconds': args.offset, 'source_seconds': args.seconds,
        'model_manifest_sha256': args.manifest_sha256, 'packet_ms': args.packet_ms,
        'actual_browser_measured': False, 'public_network_measured': False,
        'translation_quality_measured': False, 'accuracy_improvement_verified': False,
        'publisher_caption_scoring_completed': False,
        'one_hour_wall_clock_endurance_verified': False,
        'checkpoints': [], 'endpoint_count': 0, 'identical_retry_packets': 0}
    durations, arrivals, completed_text = [], [], []
    last_text = None
    service = None
    at = time.monotonic()
    try:
        model = load_model_manifest(args.manifest, args.manifest_sha256)
        report.update(model_id=model.model_id, model_revision=model.revision,
                      model_license_id=model.license_id, asset_verification_seconds=time.monotonic() - at)
        with OnlineProcess(args.manifest, args.manifest_sha256) as service, wave.open(str(args.audio), 'rb') as audio:
            audio.setpos(args.offset * 16000)
            started = time.monotonic()
            session, chain, sequence, position = str(uuid4()), ZERO_CHAIN, 0, 0
            packet_samples = args.packet_ms * 16
            while position < args.seconds * 16000:
                count = min(packet_samples, args.seconds * 16000 - position)
                pcm = audio.readframes(count)
                if len(pcm) != count * 2: raise ValueError('truncated source audio')
                deadline = started + (position + count) / 16000
                if args.wall_clock:
                    while time.monotonic() < deadline:
                        time.sleep(min(.05, max(0, deadline - time.monotonic())))
                packet = Packet(session, sequence, position, pcm, chain)
                sent = time.monotonic()
                result = service.accept(packet)
                elapsed = time.monotonic() - sent
                durations.append(elapsed)
                if (result['partial_text'].strip() and result['partial_text'] != last_text
                        or any(e['text'].strip() for e in result['endpoints'])):
                    arrivals.append(time.monotonic() - started)
                last_text = result['partial_text']
                completed_text.extend(e['text'] for e in result['endpoints'])
                report['endpoint_count'] += len(result['endpoints'])
                if sequence % max(1, 1000 // args.packet_ms) == 0:
                    report['checkpoints'].append({'audio_end_seconds': (position + count) / 16000,
                        'request_seconds': elapsed, 'partial_text_sha256': hashlib.sha256(last_text.encode()).hexdigest(),
                        'source_chain_sha256': result['source_chain_sha256']})
                if sequence % max(1, 10000 // args.packet_ms) == 0:
                    repeated = service.accept(packet)
                    if not repeated['replayed'] or repeated['source_chain_sha256'] != result['source_chain_sha256']:
                        raise ValueError('identical packet retry evidence mismatch')
                    report['identical_retry_packets'] += 1
                position, sequence, chain = result['accepted_samples'], sequence + 1, result['source_chain_sha256']
            flush_started = time.monotonic()
            final = service.accept(Packet(session, sequence, position, b'', chain, True))
            report['flush_request_seconds'] = time.monotonic() - flush_started
            if any(e['text'].strip() for e in final['endpoints']):
                arrivals.append(time.monotonic() - started)
            completed_text.extend(e['text'] for e in final['endpoints'])
            report.update(endpoint_count=report['endpoint_count'] + len(final['endpoints']),
                accepted_samples=final['accepted_samples'], input_packet_count=sequence,
                final_source_chain_sha256=final['source_chain_sha256'],
                replay_and_drain_seconds=time.monotonic() - started)
            if final['accepted_samples'] != args.seconds * 16000 or not final['closed']:
                raise ValueError('incomplete native audio prefix')
            report['native_inference_completed'] = True
        if reference is not None:
            from lecture_copilot.asr.benchmark import errors, normalize
            ref = [w for words in reference.references for w in words]
            hyp = normalize(' '.join(completed_text)).split()
            report['publisher_caption_global_wer'] = errors(ref, hyp).model_dump()
            report['caption_source'] = reference.source
            report['publisher_caption_scoring_completed'] = True
        report['status'] = 'completed'
    except Exception as error:  # noqa: BLE001 - native failures need a redacted, incomplete receipt.
        report.update(status='failed', error_type=type(error).__name__)
    report['request_seconds'] = distribution(durations)
    report['first_nonempty_update_seconds'] = arrivals[0] if arrivals else None
    report['nonempty_update_gap_seconds'] = distribution([b - a for a, b in itertools.pairwise(arrivals)])
    report['cleanup_completed'] = service is None or (
        getattr(service, '_process', None) is None and getattr(service, '_memory', None) is None)
    with args.output.open('x') as stream: json.dump(report, stream, indent=2); stream.write('\n')
    return int(report['status'] != 'completed')


if __name__ == '__main__': raise SystemExit(main())

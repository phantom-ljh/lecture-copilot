"""Reconstruct stage arrivals from paced HTTP receipts, never browser display claims."""
import argparse
import hashlib
import itertools
import json
import math
import re
from pathlib import Path


def distribution(values):
    ordered = sorted(values)
    return {'count': len(ordered), 'mean': sum(ordered) / len(ordered) if ordered else None,
            'p95': ordered[math.ceil(len(ordered) * .95) - 1] if ordered else None,
            'max': ordered[-1] if ordered else None}


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 7200:
        raise ValueError('invalid timing receipt')
    return value


def stage_summary(arrivals, duration):
    times = sorted(arrivals)
    # Count silence at both boundaries: a response arriving only during drain must
    # not turn a full recording without updates into an apparently fast run.
    boundaries = [0, *[t for t in times if t <= duration], duration]
    return {'verified_arrivals': len(times), 'arrivals_during_capture': len(boundaries) - 2,
            'first_arrival_from_capture_start_seconds': times[0] if times else None,
            'successful_arrival_gap_seconds': distribution([b - a for a, b in itertools.pairwise(times)]),
            'max_update_free_seconds_during_capture': max(b - a for a, b in itertools.pairwise(boundaries))}


def changed_content_summary(frames, duration):
    """Exclude empty, repeated and unverifiable payloads from text-change cadence."""
    changed, previous = [], None
    counts = {'empty_frames': 0, 'duplicate_frames': 0, 'unknown_fingerprint_frames': 0}
    empty = hashlib.sha256(b'').hexdigest()
    for arrival, fingerprint in sorted(frames, key=lambda frame: frame[0]):
        if not isinstance(fingerprint, str) or not re.fullmatch('[0-9a-f]{64}', fingerprint):
            counts['unknown_fingerprint_frames'] += 1
        elif fingerprint == empty:
            counts['empty_frames'] += 1
        elif fingerprint == previous:
            counts['duplicate_frames'] += 1
        else:
            changed.append(arrival)
            previous = fingerprint
    return {**stage_summary(changed, duration), **counts,
            'definition': 'nonempty payload fingerprint differs from preceding known nonempty payload; '
                          'not semantic novelty, speech coverage or browser display'}


def analyze(report):
    if (not isinstance(report, dict)
            or report.get('scope') != 'native_wall_clock_capture_and_preview_loopback_http'
            or type(report.get('unique_audio_seconds')) is not int
            or not 15 <= report['unique_audio_seconds'] <= 3600
            or report['unique_audio_seconds'] % 15
            or report.get('status') not in ('completed', 'failed', 'incomplete')):
        raise ValueError('unsupported paced replay receipt')
    duration = report['unique_audio_seconds']
    items = report.get('items')
    if not isinstance(items, list) or len(items) > 2000:
        raise ValueError('invalid receipt budget')
    english, bilingual, tails, asr, observations, statuses = [], [], [], [], {}, {}
    english_frames, chinese_frames = [], []
    for item in items:
        if not isinstance(item, dict) or item.get('kind') not in ('formal', 'preview'):
            raise ValueError('invalid receipt kind')
        if item['kind'] != 'preview':
            continue
        end, status = item.get('end_seconds'), item.get('status')
        if (type(end) is not int or end not in range(3, duration + 1, 3) or end in observations
                or status not in ('completed', 'client_busy', 'server_busy', 'failed')):
            raise ValueError('invalid scheduled preview outcome')
        observations[end] = item
        statuses[status] = statuses.get(status, 0) + 1
        # Older failed receipts did not retain their first frame. Do not invent it.
        has_english = status == 'completed' or item.get('english_source_binding_valid') is True
        if not has_english:
            continue
        if status == 'completed' and item.get('source_binding_valid') is not True:
            raise ValueError('unverified preview completion')
        if status not in ('completed', 'failed'):
            raise ValueError('unexpected first-frame evidence')
        lag = number(item.get('schedule_lag_seconds'))
        first = number(item.get('english_first_frame_seconds'))
        arrival = end + lag + first
        drain = report.get('wall_clock_replay_and_drain_seconds')
        if drain is not None and arrival > number(drain) + .05:
            raise ValueError('arrival exceeds observation period')
        english.append(arrival)
        english_frames.append((arrival, item.get('transcript_sha256') if status == 'completed'
                               else item.get('english_transcript_sha256')))
        if status == 'completed':
            final = number(item.get('bilingual_completed_seconds'))
            if final < first or (drain is not None and end + lag + final > drain + .05):
                raise ValueError('invalid stage order')
            bilingual.append(end + lag + final)
            chinese_frames.append((end + lag + final, item.get('translated_text_sha256')))
            tails.append(final - first)
            if item.get('asr_result_inference_seconds') is not None:
                asr.append(number(item['asr_result_inference_seconds']))
    planned = duration // 3
    return {'schema_version': '1', 'scope': 'derived_paced_http_arrival_cadence',
            'new_native_inference_measured': False, 'browser_display_measured': False,
            'release_ready_verified': False, 'source_status': report['status'],
            'unique_audio_seconds': duration, 'planned_attempts': planned,
            'recorded_attempts': len(observations), 'missing_attempts': planned - len(observations),
            'all_scheduled_attempts_recorded': len(observations) == planned,
            'outcome_counts': statuses,
            'failed_attempts_without_preserved_english': sum(
                i['status'] == 'failed' and i.get('english_source_binding_valid') is not True
                for i in observations.values()),
            'english': stage_summary(english, duration), 'bilingual': stage_summary(bilingual, duration),
            'changed_english_payload': changed_content_summary(english_frames, duration),
            'changed_chinese_payload': changed_content_summary(chinese_frames, duration),
            'completion_after_english_seconds': distribution(tails),
            'successful_asr_inference_seconds': distribution(asr)}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate receipt key')
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.receipt.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('receipt budget exceeded')
        data = args.receipt.read_bytes()
        result = analyze(json.loads(data, object_pairs_hook=unique_object))
        result['source_receipt_sha256'] = hashlib.sha256(data).hexdigest()
        result['analyzer_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(result, stream, indent=2, allow_nan=False)
            stream.write('\n')
        return 0
    except (OSError, ValueError, TypeError, KeyError):
        print('Cadence analysis failed; require a valid receipt and new output path.')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

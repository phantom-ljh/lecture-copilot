"""Text-free tail-latency statistics for bounded production-service replay reports."""
import argparse
import json
import math
from itertools import pairwise
from pathlib import Path


def distribution(values):
    if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
        raise ValueError('finite nonnegative latency required')
    ordered = sorted(values)
    return {'count': len(values), 'p50_seconds': ordered[math.ceil(len(values) * .5) - 1]
            if values else None, 'p95_seconds': ordered[math.ceil(len(values) * .95) - 1]
            if values else None, 'max_seconds': max(values, default=None)}


def summarize(report):
    if (report.get('scope') != 'local_service_audio_replay'
            or report.get('scheduling_policy') != 'serial'
            or type(report.get('paced')) is not bool
            or not isinstance(report.get('chunks'), list) or len(report['chunks']) > 360):
        raise ValueError('bounded serial replay report required')
    chunks = report['chunks']
    arrivals, arrived = [], 0
    for sequence, item in enumerate(chunks):
        if item.get('sequence') != sequence:
            raise ValueError('continuous replay sequence required')
        distribution([item['audio_seconds']])
        arrived += item['audio_seconds']
        arrivals.append(arrived)
    successful = [item for item in chunks if item['status'] == 'completed']
    translations = [item for item in successful if item['translation_status'] == 'completed']

    def values(key, selected):
        result = [item[key] for item in selected if item.get(key) is not None]
        return distribution(result)

    simulated_finish = [arrival + item['simulated_completion_delay_seconds']
                        for arrival, item in zip(arrivals, chunks)
                        if item['status'] == 'completed' and item['translation_status'] == 'completed']
    simulated_first_sample_wait = [item['audio_seconds'] + item['simulated_completion_delay_seconds']
                                   for item in translations]
    observed_first_sample_wait = [item['audio_seconds'] + item['observed_completion_delay_seconds']
                                  for item in translations
                                  if item.get('observed_completion_delay_seconds') is not None]
    result = {
        'schema_version': '1', 'scope': 'serial_service_replay_latency_summary',
        'status': report['status'], 'paced': report['paced'],
        'attempted_chunks': len(chunks), 'completed_chunks': len(successful),
        'translated_chunks': len(translations),
        'empty_speech_chunks': sum(item['translation_status'] == 'empty' for item in successful),
        'timestamp_recovery_chunks': sum(item.get('native_decode_timing', {}).get(
            'alignment_retry_seconds') is not None for item in chunks),
        'asr_service': values('asr_seconds', [item for item in chunks if item.get('failed_stage') != 'asr']),
        'translation_service': values('translation_seconds', translations),
        'completed_processing': values('processing_seconds', successful),
        'simulated_last_sample_to_translation': values('simulated_completion_delay_seconds', translations),
        'simulated_first_sample_to_translation': distribution(simulated_first_sample_wait),
        'simulated_translation_refresh_gap': distribution([right - left for left, right in
            pairwise(simulated_finish)]),
        'observed_last_sample_to_translation': values('observed_completion_delay_seconds', translations)
            if report['paced'] else None,
        'observed_first_sample_to_translation': distribution(observed_first_sample_wait)
            if report['paced'] else None,
        'browser_network_latency_measured': False, 'semantic_translation_accuracy_measured': False,
        'quantile_policy': 'nearest-rank',
        'note': 'First-sample waits include the complete audio chunk accumulation interval; '
                'not word-level latency. Serial simulated arrivals cannot prove wall-clock endurance. '
                'Refresh gaps exclude empty/failed translation windows and are not DOM measurements.',
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        with args.report.open('rb') as stream:
            data = stream.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError('report budget exceeded')
        summary = summarize(json.loads(data))
        with args.output.open('x') as output:
            json.dump(summary, output, indent=2, allow_nan=False)
            output.write('\n')
    except (ValueError, KeyError, TypeError, OSError):
        print('{"status":"invalid_report_or_output"}')
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

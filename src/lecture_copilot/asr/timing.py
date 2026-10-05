"""Measured collection service costs and explicitly simulated serial audio arrivals."""
import math


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)] if ordered else None


def processing_timing(corpus, run, evidence):
    # Evidence is constructed only after receipt/source/plan verification, in the
    # same read-only database snapshot used for the accuracy report.
    calls = evidence['service_calls']
    arrival, finish, rows = 0., 0., []
    for sample, call in zip(corpus.samples, calls, strict=True):
        arrival += sample.duration_seconds
        started = max(arrival, finish)
        finish = started + call['service_call_seconds']
        rows.append({**call, 'audio_seconds': sample.duration_seconds,
            'simulated_arrival_seconds': arrival, 'simulated_start_seconds': started,
            'simulated_finish_seconds': finish, 'simulated_queue_wait_seconds': started - arrival,
            'simulated_result_delay_seconds': finish - arrival})
    audio = sum(sample.duration_seconds for sample in corpus.samples)
    service = sum(call['service_call_seconds'] for call in calls)
    successful = [call['service_call_seconds'] for call in calls if call['status'] == 'completed']
    failure = sum(call['service_call_seconds'] for call in calls if call['status'] != 'completed')
    inference = [p.inference_seconds for p in run.predictions if p.status == 'completed']
    return {'run_id': run.run_id, 'scope': 'verified_asr_collection_service_calls',
        'native_readiness_verified': False, 'observed_live_capture': False,
        'audio_seconds': audio, 'service_call_seconds_all_outcomes': service,
        'service_call_real_time_factor_all_outcomes': service / audio,
        'failed_or_timeout_service_seconds': failure,
        'service_call_seconds_first_sample': calls[0]['service_call_seconds'],
        'service_call_seconds_p50_all_outcomes': percentile([c['service_call_seconds'] for c in calls], .5),
        'service_call_seconds_p95_all_outcomes': percentile([c['service_call_seconds'] for c in calls], .95),
        'service_call_seconds_p95_completed': percentile(successful, .95),
        'provider_inference_seconds_completed': sum(inference) if inference else None,
        'serial_replay': {'kind': 'simulation_from_measured_service_calls',
            'order': 'corpus_sample_order', 'arrival_rule': 'end_of_consecutive_audio_clip',
            'failed_calls_consume_time': True, 'translation_and_summary_included': False,
            'max_queue_wait_seconds': max(row['simulated_queue_wait_seconds'] for row in rows),
            'max_result_delay_seconds': max(row['simulated_result_delay_seconds'] for row in rows),
            'drain_seconds_after_last_audio': finish - arrival, 'samples': rows}}

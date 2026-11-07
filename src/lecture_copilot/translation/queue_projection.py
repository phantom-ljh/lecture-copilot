"""Deterministic single-worker FIFO projection, not a live endurance benchmark."""
import math
from bisect import bisect_right
from itertools import islice


def _positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def project_queue(service_seconds, *, arrival_interval_seconds, horizon_seconds=3600,
                  first_call_seconds=None):
    """Repeat observed warm durations; optionally replace the first with a cold call.

    Assumes one worker, constant arrivals, unlimited FIFO, no drops/retries, fixed
    service cost distribution and no ASR/network contention. No real-time wait.
    """
    durations = tuple(islice(service_seconds, 10001))
    if (not durations or len(durations) > 10000 or not all(_positive(d) for d in durations)
            or not _positive(arrival_interval_seconds) or not _positive(horizon_seconds)
            or (first_call_seconds is not None and not _positive(first_call_seconds))):
        raise ValueError('bounded finite positive service times and schedule required')
    requested = horizon_seconds / arrival_interval_seconds
    if requested > 100000:
        raise ValueError('projection exceeds request budget')
    count = max(1, math.ceil(requested))
    finishes, waits, latencies = [], [], []
    max_waiting = 0
    work = 0
    for index in range(count):
        arrival = index * arrival_interval_seconds
        outstanding = len(finishes) - bisect_right(finishes, arrival)
        max_waiting = max(max_waiting, max(0, outstanding - 1))
        duration = (first_call_seconds if index == 0 and first_call_seconds is not None
                    else durations[index % len(durations)])
        start = max(arrival, finishes[-1] if finishes else 0)
        waits.append(start - arrival)
        finishes.append(start + duration)
        latencies.append(finishes[-1] - arrival)
        work += duration
        if not math.isfinite(finishes[-1]) or not math.isfinite(work):
            raise ValueError('projection exceeds finite time range')
    return {
        'kind': 'derived_fifo_projection_not_live_test', 'requests': count,
        'observed_warm_durations': len(durations), 'arrival_interval_seconds': arrival_interval_seconds,
        'horizon_seconds': horizon_seconds, 'first_call_override': first_call_seconds,
        'mean_wait_seconds': sum(waits) / count, 'max_wait_seconds': max(waits),
        'p95_response_seconds': sorted(latencies)[math.ceil(count * .95) - 1],
        'max_waiting_before_arrival': max_waiting,
        'unfinished_at_horizon': count - bisect_right(finishes, horizon_seconds),
        'drain_seconds': max(0, finishes[-1] - horizon_seconds),
        'offered_work_ratio': work / horizon_seconds,
    }

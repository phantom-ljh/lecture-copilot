import pytest

from lecture_copilot.translation.queue_projection import project_queue


def test_idle_worker_never_accumulates_wait():
    r=project_queue([1],arrival_interval_seconds=2,horizon_seconds=6)
    assert r['requests']==3 and r['max_wait_seconds']==0
    assert r['unfinished_at_horizon']==0 and r['drain_seconds']==0
    assert r['p95_response_seconds']==1 and r['offered_work_ratio']==.5


def test_slow_worker_retains_wait_and_drain_at_end():
    r=project_queue([3],arrival_interval_seconds=2,horizon_seconds=6)
    assert r['requests']==3 and r['mean_wait_seconds']==1 and r['max_wait_seconds']==2
    assert r['p95_response_seconds']==5 and r['drain_seconds']==3
    assert r['unfinished_at_horizon']==1 and r['offered_work_ratio']==1.5


def test_cold_call_is_applied_once_and_queue_count_excludes_in_service():
    r=project_queue([1],arrival_interval_seconds=1,horizon_seconds=3,first_call_seconds=10)
    assert r['max_wait_seconds']==9 and r['drain_seconds']==9
    assert r['max_waiting_before_arrival']==1 and r['unfinished_at_horizon']==3


def test_arrivals_exclude_horizon_and_repeat_observations():
    r=project_queue([1,2],arrival_interval_seconds=3,horizon_seconds=10)
    assert r['requests']==4 and r['observed_warm_durations']==2
    assert r['drain_seconds']==1 and r['offered_work_ratio']==.6


def test_tiny_horizon_still_contains_initial_arrival():
    r=project_queue([1e-308],arrival_interval_seconds=1e308,horizon_seconds=1e-308)
    assert r['requests']==1


@pytest.mark.parametrize('durations,interval,horizon,cold',[
    ([],1,10,None),([0],1,10,None),([-1],1,10,None),([True],1,10,None),
    ([float('nan')],1,10,None),([1],0,10,None),([1],1,float('inf'),None),
    ([1],1,10,-1),([1],.00001,3600,None),([1]*10001,1,10,None),
    ([1],1e-308,1e308,None),
    ([1e308],1e307,1e308,None),
])
def test_invalid_or_unbounded_schedules_rejected(durations,interval,horizon,cold):
    with pytest.raises(ValueError):
        project_queue(durations,arrival_interval_seconds=interval,horizon_seconds=horizon,
                      first_call_seconds=cold)

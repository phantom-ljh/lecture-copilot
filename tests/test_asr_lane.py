from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from lecture_copilot.asr.audio import ASRTimeout
from lecture_copilot.asr.lane import ASRLane, ASRLaneBusy
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.capture.preview import PreviewBusy, PreviewRuntime
from lecture_copilot.config import Settings
from test_pipeline_warmup import warm_worker


def test_formal_waiter_prevents_a_new_preview_from_overtaking():
    lane = ASRLane()
    lease = lane.preview()
    import threading
    entered, finish = threading.Event(), threading.Event()
    def formal():
        with lane.formal():
            entered.set()
            assert finish.wait(3)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(formal)
        with lane.condition:
            assert lane.condition.wait_for(lambda: lane.waiting == 1, 3)
        with pytest.raises(ASRLaneBusy):
            lane.preview()
        lease.release()
        assert entered.wait(3)
        lease.release()  # A stale lease cannot release the new formal owner.
        with pytest.raises(ASRLaneBusy):
            lane.preview()
        finish.set()
        future.result(timeout=3)
    lane.preview().release()


def test_formal_timeout_does_not_steal_active_lease_or_leave_waiters(monkeypatch):
    lane = ASRLane()
    lease = lane.preview()
    monkeypatch.setattr(lane.condition, 'wait_for', lambda predicate, timeout: False)
    with pytest.raises(TimeoutError):
        with lane.formal():
            pytest.fail('timed out admission must not execute')
    assert lane.waiting == 0 and lane.active
    lease.release()
    assert not lane.active


@pytest.mark.parametrize('fail', [False, True])
def test_preview_releases_heavy_lane_before_response_or_translation(monkeypatch, fail):
    value = PreviewRuntime(Settings(_env_file=None, enable_live_preview=True,
                                    enable_shared_asr_lane=True))
    def transcribe(*args):
        if fail:
            raise RuntimeError('fixture')
        return 'raw result'
    monkeypatch.setattr(value, '_transcribe', transcribe)
    try:
        with value.admission():
            if fail:
                with pytest.raises(RuntimeError):
                    value.transcribe(None, 0)
            else:
                assert value.transcribe(None, 0) == 'raw result'
            # Preview admission/HTTP response is still held, but ASR is already free.
            with value.formal_asr_admission():
                assert value._asr_lane.active
            assert not value._asr_lane.active
        with pytest.raises(PreviewBusy):
            value.transcribe(None, 0)
    finally:
        value.close()


def test_busy_preview_rejects_before_audio_buffer_or_agreement_can_mutate():
    value = PreviewRuntime(Settings(_env_file=None, enable_live_preview=True,
                                    enable_shared_asr_lane=True))
    buffer, agreement = value.audio_buffer, value._agreement_input
    try:
        with value.formal_asr_admission():
            with pytest.raises(PreviewBusy):
                with value.admission():
                    pytest.fail('busy preview must not reach source preparation')
        assert value.audio_buffer is buffer and value._agreement_input is agreement
        with value.admission():
            pass
        assert not value._asr_lane.active
    finally:
        value.close()


def test_actual_worker_waits_before_model_load_and_is_reused_after_admission(tmp_path):
    lane = ASRLane()
    service = WarmTranscriptionService(tmp_path, 10, worker_target=warm_worker)
    service.native_admission = lane.formal
    lease = lane.preview()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(service.warmup)
            with lane.condition:
                assert lane.condition.wait_for(lambda: lane.waiting == 1, 3)
            assert not (tmp_path / 'loads').exists()
            lease.release()
            future.result(timeout=10)
        assert (tmp_path / 'loads').read_text().splitlines() == ['load']
        assert not lane.active
    finally:
        lease.release()
        service.close()


def test_warm_service_maps_lane_timeout_without_starting_worker(tmp_path):
    @contextmanager
    def unavailable():
        raise TimeoutError('fixture private detail')
        yield
    service = WarmTranscriptionService(tmp_path, 10, worker_target=warm_worker)
    service.native_admission = unavailable
    try:
        with pytest.raises(ASRTimeout) as error:
            service.warmup()
        assert 'private' not in str(error.value) and service._process is None
    finally:
        service.close()


@pytest.mark.parametrize('fields', [
    {}, {'enable_live_preview': True, 'asr_reuse_worker': False},
    {'enable_live_preview': True, 'enable_preview_formal_priority': False},
])
def test_shared_lane_requires_the_supported_priority_and_worker_configuration(fields):
    with pytest.raises(ValueError, match='shared ASR lane requires'):
        Settings(_env_file=None, enable_shared_asr_lane=True, **fields)

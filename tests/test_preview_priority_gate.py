import pytest

from lecture_copilot.capture.preview_priority import PreviewPriorityGate
from lecture_copilot.config import Settings


def test_busy_deadline_idle_reset_and_policy_changes():
    now = [100.0]
    gate = PreviewPriorityGate(lambda: now[0])
    assert gate.blocked(True, 3)
    now[0] += 2.99
    assert gate.blocked(True, 3)
    now[0] += .01
    assert not gate.blocked(True, 3)
    now[0] += 60
    assert not gate.blocked(True, 3)
    assert not gate.blocked(False, 3)
    assert gate.blocked(True, 3)
    assert gate.blocked(True, 0)
    now[0] += 1000
    assert gate.blocked(True, 0)
    assert gate.blocked(True, 3)


@pytest.mark.parametrize('seconds', [-1, 11, float('inf'), float('nan')])
def test_invalid_budget_rejected(seconds):
    with pytest.raises(ValueError):
        Settings(_env_file=None, preview_formal_wait_seconds=seconds)


def test_shared_lane_cannot_claim_bounded_wait():
    with pytest.raises(ValueError, match='independent ASR workers'):
        Settings(_env_file=None, enable_shared_asr_lane=True, preview_formal_wait_seconds=3)

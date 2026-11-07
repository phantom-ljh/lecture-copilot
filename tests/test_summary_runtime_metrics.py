import pytest

from tools.summary_runtime_metrics import memory_fields


def test_memory_fields_use_kernel_units_and_ignore_other_numbers():
    assert memory_fields('Name:\tpython\nPid:\t42\nVmRSS:\t1234 kB\nVmHWM:\t5678 kB\n') == {
        'VmRSS': 1234, 'VmHWM': 5678}


@pytest.mark.parametrize('text', ['', 'VmRSS: 12 kB', 'VmRSS: -1 kB\nVmHWM: 2 kB',
    'VmRSS: 12 MB\nVmHWM: 13 kB', 'VmRSS: unknown kB\nVmHWM: 3 kB'])
def test_missing_or_invalid_measurement_is_not_reported_as_zero(text):
    with pytest.raises(ValueError):
        memory_fields(text)

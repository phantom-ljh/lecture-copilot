import json
import os
import sys

import pytest

from tools.measure_native_resources import measure, sample


def test_sampler_selects_session_and_handles_disappearing_process(tmp_path):
    for pid, session, pages in [(1, 100, 4), (2, 100, 7), (3, 200, 100)]:
        entry = tmp_path/str(pid)
        entry.mkdir()
        fields = ['0'] * 22
        fields[3], fields[21] = str(session), str(pages)
        (entry/'stat').write_text(f'{pid} (name with ) brackets) ' + ' '.join(fields))
    (tmp_path/'4').mkdir()
    assert sample(100, tmp_path) == {
        'rss_sum_bytes': 11 * os.sysconf('SC_PAGE_SIZE'), 'processes': 2}


@pytest.mark.parametrize('timeout,code,status', [(2, 'pass', 'completed'),
                                              (.1, 'import time; time.sleep(10)', 'timed_out'),
                                              (2, 'raise SystemExit(3)', 'failed')])
def test_real_child_exit_and_timeout_are_recorded(tmp_path, timeout, code, status):
    output = tmp_path/'resources.json'
    result = measure([sys.executable, '-c', code], output, timeout=timeout, interval=.05)
    report = json.loads(output.read_text())
    assert report['status'] == status
    assert result == {'completed': 0, 'timed_out': 124, 'failed': 3}[status]
    assert report['wall_seconds'] < 5
    assert report['waited_process_tree_cpu_seconds'] >= 0
    with pytest.raises(FileExistsError):
        measure(['never-start'], output)


def test_live_child_is_visible_through_pid_namespace(tmp_path):
    output = tmp_path/'resources.json'
    assert measure([sys.executable, '-c', 'import time; time.sleep(.3)'],
                   output, timeout=2, interval=.05) == 0
    report = json.loads(output.read_text())
    assert report['peak_sampled_rss_sum_bytes'] > 0
    assert any(row['processes'] > 0 for row in report['samples'])


@pytest.mark.parametrize('timeout', [float('nan'), float('inf'), 0, -1])
def test_invalid_budget_does_not_launch_child(tmp_path, timeout):
    with pytest.raises(ValueError):
        measure(['never-start'], tmp_path/'resources.json', timeout=timeout)

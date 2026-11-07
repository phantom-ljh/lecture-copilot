"""Linux-only process-session resource sampling for explicit native benchmarks.

RSS sums count shared pages more than once; this is not proportional memory usage.
CPU totals include waited-for children. Sampling can miss short-lived peaks.
"""
import argparse
import json
import math
import os
import resource
import signal
import subprocess
import time
from pathlib import Path


def host_session(pid):
    """Resolve a child PID when /proc is mounted outside our PID namespace."""
    namespace = os.readlink('/proc/self/ns/pid')
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if os.readlink(entry/'ns/pid') != namespace:
                continue
            for line in (entry/'status').read_text().splitlines():
                if line.startswith('NSpid:') and int(line.split()[-1]) == pid:
                    return int((entry/'stat').read_text().rsplit(')', 1)[1].split()[3])
        except (OSError, ValueError, IndexError):
            continue
    return None


def sample(session, proc=Path('/proc')):
    rss, processes = 0, 0
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = (entry/'stat').read_text().rsplit(')', 1)[1].split()
            if int(fields[3]) == session:
                rss += max(0, int(fields[21])) * os.sysconf('SC_PAGE_SIZE')
                processes += 1
        except (OSError, ValueError, IndexError):
            continue  # A process can exit between listing and reading stat.
    return {'rss_sum_bytes': rss, 'processes': processes}


def measure(command, output, *, timeout=1200, interval=0.2):
    if output.exists():
        raise FileExistsError(output)
    if not command or not math.isfinite(timeout) or timeout <= 0 or not 0.05 <= interval <= 5:
        raise ValueError('command and bounded sampling settings required')
    stream = output.open('x')
    stream.write('{"status":"incomplete"}\n')
    stream.flush()
    started = time.monotonic()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    try:
        process = subprocess.Popen(command, start_new_session=True)
    except BaseException:
        stream.close()
        raise
    records = []
    timed_out = False
    interrupted = False
    session = None
    try:
        while process.poll() is None:
            session = session or host_session(process.pid)
            records.append({'elapsed_seconds': time.monotonic() - started,
                            **sample(session)})
            if time.monotonic() - started >= timeout:
                timed_out = True
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        # Also reap orphaned benchmark workers in this newly-created session.
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        wall = time.monotonic() - started
        cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
        report = {'scope': 'linux_benchmark_process_session_resources',
                  'status': 'interrupted' if interrupted else 'timed_out' if timed_out else
                            'completed' if process.returncode == 0 else 'failed',
                  'exit_code': process.returncode, 'wall_seconds': wall,
                  'waited_process_tree_cpu_seconds': cpu,
                  'average_cpu_cores': cpu / wall,
                  'peak_sampled_rss_sum_bytes': max((r['rss_sum_bytes'] for r in records), default=0),
                  'sampling_interval_seconds': interval, 'samples': records,
                  'limitations': 'RSS sum double-counts shared pages; sampling misses brief peaks; '
                                 'CPU excludes descendants not waited for by their parent; '
                                 'not total host usage or one-hour endurance.'}
        with stream:
            stream.seek(0)
            stream.truncate()
            json.dump(report, stream, indent=2)
            stream.write('\n')
    return 130 if interrupted else 124 if timed_out else process.returncode


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--timeout', type=float, default=1200)
    parser.add_argument('--interval', type=float, default=.2)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    raise SystemExit(measure(command, args.output, timeout=args.timeout, interval=args.interval))

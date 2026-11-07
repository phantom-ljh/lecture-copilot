"""Benchmark-only llama.cpp wrapper; samples its own process across PID namespaces."""
import json
import os
import resource
import runpy
import sys
import threading
import time
from pathlib import Path


def memory_fields(status):
    values = {}
    for line in status.splitlines():
        name, _, value = line.partition(':')
        if name in {'VmRSS', 'VmHWM'}:
            parts = value.split()
            if len(parts) != 2 or parts[1] != 'kB' or not parts[0].isdigit():
                raise ValueError('invalid process memory value')
            values[name] = int(parts[0])
    if set(values) != {'VmRSS', 'VmHWM'}:
        raise ValueError('process memory fields unavailable')
    return values


def serve(path, server_args):
    stop = threading.Event()
    peak_rss = 0
    started = time.monotonic()
    def sample():
        nonlocal peak_rss
        usage = resource.getrusage(resource.RUSAGE_SELF)
        try:
            fields = memory_fields(Path('/proc/self/status').read_text())
            peak_rss = max(peak_rss, fields['VmRSS'])
            data = {'valid': True, 'peak_sampled_rss_kib': peak_rss,
                    'vm_hwm_kib': fields['VmHWM'], 'getrusage_maxrss_kib': usage.ru_maxrss}
        except (OSError, ValueError):
            data = {'valid': False, 'error': 'self process memory unavailable'}
        data.update(measurement='in-process /proc/self/status and RUSAGE_SELF',
            elapsed_seconds=time.monotonic() - started, cpu_seconds=usage.ru_utime + usage.ru_stime,
            pid=os.getpid(), interval_seconds=0.5)
        temporary = path.with_suffix('.pending')
        with temporary.open('w') as handle:
            json.dump(data, handle, indent=2); handle.write('\n'); handle.flush(); os.fsync(handle.fileno())
        temporary.replace(path)
    def monitor():
        while not stop.wait(0.5):
            sample()
    sample()
    thread = threading.Thread(target=monitor, daemon=True); thread.start()
    try:
        sys.argv = ['llama_cpp.server', *server_args]
        runpy.run_module('llama_cpp.server', run_name='__main__')
    finally:
        stop.set(); thread.join(timeout=2); sample()


if __name__ == '__main__':
    serve(Path(sys.argv[1]), sys.argv[2:])

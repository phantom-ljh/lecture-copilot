"""Bounded native summary diagnostics with durable start/end events and raw replies.

Use only intentionally selected diagnostic text: outputs contain the supplied text.
No audio/ASR, independent semantic grading or production acceptance is implied.
"""
import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from lecture_copilot.summaries.models import SummaryInput
from lecture_copilot.summaries.provider import MAX_HTTP_BYTES, chat_payload, endpoint_address
from lecture_copilot.summaries.service import IsolatedSummaryService

RECIPE = 'baseline'
BASE_CHAT_PAYLOAD = chat_payload


def apply_recipe(name):
    global RECIPE, chat_payload
    if name not in {'baseline', 'scoped-terms-experiment'}:
        raise ValueError('unknown diagnostic recipe')
    from lecture_copilot.summaries import provider, service
    selected = BASE_CHAT_PAYLOAD
    if name == 'scoped-terms-experiment':
        # This module is deliberately outside the installed application package.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from summary_recipe_candidate import payload
        def selected(source, model):
            return payload(BASE_CHAT_PAYLOAD, source, model)
    provider.chat_payload = service.chat_payload = chat_payload = selected
    RECIPE = name


def durable_json(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write('\n'); handle.flush(); os.fsync(handle.fileno())


def append_event(handle, value):
    handle.write(json.dumps(value, ensure_ascii=False) + '\n')
    handle.flush(); os.fsync(handle.fileno())


def make_source(case, suite_hash):
    texts = case['sentences']
    return SummaryInput(capture_id=uuid5(NAMESPACE_URL, suite_hash + case['id']),
        requested_language='en', end_sequence=0,
        sources=[{'sequence': 0, 'transcript_sha256': hashlib.sha256('\n'.join(texts).encode()).hexdigest(),
            'audio_sha256': hashlib.sha256(('synthetic-no-audio:' + case['id']).encode()).hexdigest(),
            'start_sample': 0, 'sample_count': 480000, 'detected_language': 'en', 'timestamp_recovery': False}],
        segments=[{'id': f'0:{i}', 'sequence': 0, 'segment_index': i, 'start_seconds': i * 3,
            'end_seconds': (i + 1) * 3, 'text': text} for i, text in enumerate(texts)])


class RecordedService(IsolatedSummaryService):
    def __init__(self, endpoint, model, timeout, raw_path):
        super().__init__(endpoint, model, timeout)
        self.raw_path = raw_path

    def _run_worker(self, directory):
        subprocess.run([sys.executable, str(Path(__file__).resolve()), 'worker',
            str(directory), str(self.raw_path.resolve()), RECIPE], check=True, timeout=self.timeout_seconds,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def recorded_worker(directory, raw_path):
    from lecture_copilot.summaries import provider, worker
    original = provider.http.client.HTTPConnection
    class RecordingConnection(original):
        def getresponse(self):
            response = super().getresponse()
            read = response.read
            remaining = MAX_HTTP_BYTES + 1
            def recorded_read(*args, **kwargs):
                nonlocal remaining
                data = read(*args, **kwargs)
                with Path(raw_path).open('ab') as handle:
                    handle.write(data[:remaining]); handle.flush(); os.fsync(handle.fileno())
                remaining = max(0, remaining - len(data))
                return data
            response.read = recorded_read
            return response
    provider.http.client.HTTPConnection = RecordingConnection
    sys.argv = [sys.argv[0], directory]
    worker.main()


def run(suite_path, output, endpoint, model, timeout=45, budget=360, service_factory=RecordedService):
    endpoint_address(endpoint)
    if not 1 <= timeout <= 90 or not timeout <= budget <= 900:
        raise ValueError('invalid diagnostic time budget')
    payload = suite_path.read_bytes(); suite_hash = hashlib.sha256(payload).hexdigest()
    cases = json.loads(payload)
    if not isinstance(cases, list) or not 1 <= len(cases) <= 20:
        raise ValueError('expected 1 to 20 cases')
    ids = [c['id'] for c in cases]
    if len(ids) != len(set(ids)) or any(not isinstance(x, str) or not x for x in ids):
        raise ValueError('case ids must be unique')
    sources = [make_source(c, suite_hash) for c in cases]
    output.mkdir(parents=True, exist_ok=False)
    durable_json(output / 'plan.json', {'suite_sha256': suite_hash, 'cases': cases,
        'endpoint': endpoint, 'model': model, 'timeout_seconds': timeout, 'budget_seconds': budget,
        'recipe': RECIPE, 'scope': 'synthetic text only; no audio; no independent semantic accuracy'})
    failures = 0; started = time.monotonic()
    with (output / 'events.jsonl').open('x', encoding='utf-8') as journal:
        for index, (case, source) in enumerate(zip(cases, sources, strict=True)):
            if failures >= 3 or time.monotonic() - started + timeout > budget:
                break
            append_event(journal, {'event': 'started', 'index': index, 'case_id': case['id'],
                'source': source.model_dump(mode='json'), 'input_sha256': source.sha256,
                'request_sha256': hashlib.sha256(chat_payload(source, model)).hexdigest()})
            before = time.monotonic()
            try:
                service = service_factory(endpoint, model, timeout, output / f'{index:02}-raw.json')
                result = service.summarize(source)
                entry = {'status': 'completed', 'result': result.model_dump(mode='json')}
                failures = 0
            except Exception as exc:  # noqa: BLE001 - preserve bounded diagnostic failures.
                entry = {'status': 'failed', 'error_type': type(exc).__name__}
                failures += 1
            append_event(journal, dict(event='finished', index=index, case_id=case['id'],
                wall_seconds=time.monotonic() - before, **entry))
            print(case['id'], entry['status'], flush=True)
    result = report(output)
    durable_json(output / 'report.json', result)
    return result


def report(output):
    plan = json.loads((output / 'plan.json').read_text())
    events = (output / 'events.jsonl').read_bytes()
    lines = events.splitlines(keepends=True)
    # A crash may leave a partial final write; keep its byte count visible.
    partial = len(lines[-1]) if lines and not lines[-1].endswith(b'\n') else 0
    rows = [json.loads(line) for line in (lines[:-1] if partial else lines)]
    starts, ends = set(), {}
    for row in rows:
        index = row['index']
        if (type(index) is not int or not 0 <= index < len(plan['cases'])
                or row['case_id'] != plan['cases'][index]['id']):
            raise ValueError('journal case identity mismatch')
        if row['event'] == 'started' and index not in starts:
            starts.add(index)
        elif (row['event'] == 'finished' and index in starts and index not in ends
                and row['status'] in {'completed', 'failed'}
                and isinstance(row['wall_seconds'], (int, float))
                and math.isfinite(row['wall_seconds']) and row['wall_seconds'] >= 0):
            ends[index] = row
        else:
            raise ValueError('invalid or duplicate journal event')
    completed = [r for r in ends.values() if r['status'] == 'completed']
    times = sorted(r['wall_seconds'] for r in completed)
    all_times = sorted(r['wall_seconds'] for r in ends.values())
    return {'planned': len(plan['cases']), 'attempted': len(starts), 'completed': len(completed),
        'failed': len(ends) - len(completed), 'unfinished': len(starts - ends.keys()),
        'not_run': len(plan['cases']) - len(starts), 'incomplete_tail_bytes': partial,
        'completed_mean_seconds': statistics.mean(times) if times else None,
        'completed_p95_seconds': times[math.ceil(.95 * len(times)) - 1] if times else None,
        'finished_mean_seconds': statistics.mean(all_times) if all_times else None,
        'finished_p95_seconds': all_times[math.ceil(.95 * len(all_times)) - 1] if all_times else None,
        'semantic_accuracy': None, 'independent_human_reviews': 0}


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'worker':
        apply_recipe(sys.argv[4])
        recorded_worker(sys.argv[2], sys.argv[3]); return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--endpoint', required=True)
    parser.add_argument('--model', default='lecture-local')
    parser.add_argument('--timeout', type=float, default=45)
    parser.add_argument('--budget', type=float, default=360)
    parser.add_argument('--recipe', choices=['baseline', 'scoped-terms-experiment'], default='baseline')
    args = parser.parse_args()
    apply_recipe(args.recipe)
    print(json.dumps(run(args.suite, args.output, args.endpoint, args.model, args.timeout, args.budget), indent=2))


if __name__ == '__main__':
    main()

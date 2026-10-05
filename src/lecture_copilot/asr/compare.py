"""Verify collected ASR evidence and export an offline multi-run comparison."""
import argparse
import hashlib
import json
import sqlite3
from html import escape
from pathlib import Path

from lecture_copilot.asr.collect import (
    AudioFiles,
    CollectionHeader,
    atomic_text,
    collection_lock,
    load_receipts,
    read_audio,
    verify_receipt,
)
from lecture_copilot.asr.evaluation import (
    MAX_INPUT_BYTES,
    EvaluationCorpus,
    EvaluationRun,
    EvaluationRuns,
    evaluate,
    fingerprint,
    read_model,
)
from lecture_copilot.asr.timing import processing_timing

OUTPUT_NAMES = {'runs.json', 'report.json', 'comparison.html', 'collection-lock.sqlite3',
                'collection-lock.sqlite3-journal'}
MAX_DATABASE_BYTES = 128 * 1024 * 1024


def read_collection(path, corpus, mapping, files, sizes):
    """Read one consistent, read-only SQLite snapshot; exports are not trusted."""
    if not path.is_file() or path.stat().st_size > MAX_DATABASE_BYTES:
        raise ValueError('missing or oversized evidence database')
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)
    try:
        connection.execute('BEGIN')
        count, size = connection.execute(
            'SELECT count(*),coalesce(sum(length(data)),0) FROM header').fetchone()
        if count != 1 or size > 256 * 1024:
            raise ValueError('invalid collection header budget')
        identifier, data, sha = connection.execute('SELECT id,data,sha256 FROM header LIMIT 1').fetchone()
        if identifier != 1 or not isinstance(data, bytes) or hashlib.sha256(data).hexdigest() != sha:
            raise ValueError('corrupt collection header')
        header = CollectionHeader.model_validate_json(data)
        if header.corpus_sha256 != fingerprint(corpus) or header.audio_files_sha256 != fingerprint(mapping):
            raise ValueError('collection is bound to different inputs')
        receipts = load_receipts(connection, corpus, files, header, sizes)
        if len(receipts) != len(corpus.samples):
            raise ValueError('resume the collection before comparing')
        plan = header.plan
        run = EvaluationRun(run_id=plan.run_id, engine=plan.engine, engine_version=plan.engine_version,
            model_name=plan.model_name, model_sha256=plan.model_sha256,
            configuration_note=plan.configuration_note,
            predictions=[verify_receipt(r, corpus, files, plan, sizes) for r in receipts])
        hashes = [row[0] for row in connection.execute('SELECT sha256 FROM receipts ORDER BY sequence')]
        evidence = {'run_id': plan.run_id, 'header_sha256': sha,
            'receipt_sha256': hashes, 'plan': plan.model_dump(mode='json'),
            'service_call_seconds_all_outcomes': sum(r.service_call_seconds for r in receipts),
            'service_calls': [{'sequence': r.sequence, 'sample_id': r.sample_id,
                               'status': r.status, 'service_call_seconds': r.service_call_seconds}
                              for r in receipts],
            'failures': [{'sample_id': r.sample_id, 'error_code': r.error_code}
                         for r in receipts if r.status != 'completed']}
        return run, evidence
    finally:
        connection.close()


def number(value, *, percent=False):
    if value is None:
        return 'N/A'
    return f'{value * 100:.2f}%' if percent else f'{value:.4f}'


def table(headers, rows):
    def cells(values, tag):
        return ''.join(f'<{tag}>{escape(str(value))}</{tag}>' for value in values)
    return ('<div class="scroll"><table><thead><tr>' + cells(headers, 'th') +
            '</tr></thead><tbody>' + ''.join('<tr>' + cells(row, 'td') + '</tr>' for row in rows) +
            '</tbody></table></div>')


def metric_cells(totals):
    return [totals['sample_count'], number(totals['wer']['error_rate'], percent=True),
            number(totals['cer']['error_rate'], percent=True),
            number(totals['terms']['recall'], percent=True), number(totals['real_time_factor'])]


def render_html(report):
    """No scripts, remote resources or transcript text; escape every evidence label."""
    summary = []
    for run in report['runs']:
        coverage = run['coverage']
        summary.append([run['run_id'], run['model_name'], coverage['completed'], coverage['failed'],
                        coverage['timeout'], *metric_cells(run['common_totals'])])
    common = len(report['common_sample_ids']); excluded = len(report['excluded_sample_ids'])
    body = [f'<h1>ASR evidence report: {escape(report["corpus_id"])}</h1>',
        (f'<p>Evidence kind: <strong>{escape(report["evidence_kind"])}</strong>. '
        f'Scored intersection: {common} samples. Excluded from every score: {excluded} samples.</p>'),
        ('<p>WER/CER and terminology recall use weighted counts on the same completed samples. '
        'N/A means no denominator, not zero errors. RTF uses provider inference time only; '
        'it excludes decoding and model startup. Synthetic evidence does not establish accent accuracy. '
        'Hardware, configuration and sample selection affect comparisons; no winner is inferred.</p>'),
        table(['Run', 'Model', 'Completed', 'Failed', 'Timeout', 'Scored', 'WER', 'CER',
               'Term recall', 'Inference RTF'], summary)]
    body.extend(['<h2>Measured service costs and serial replay estimate</h2>',
        ('<p>Service time includes decoding, lazy model loading/rebuild and result checking inside each call. '
        'All outcomes, including failures/timeouts, consume time. First-sample time is not proof of a cold start. '
        'Percentiles use nearest rank; small corpora are not representative. Provider inference time remains separate. '
        'The replay is a simulation: clips arrive consecutively in corpus order after their audio duration. '
        'It excludes translation, summaries, live microphone/upload overhead and contention. '
        'Low average RTF does not certify live readiness or successful recognition. No pass/fail recommendation is inferred.</p>'),
        table(['Run', 'Audio seconds', 'All-call service seconds', 'All-call service RTF',
               'Failed/timeout seconds', 'Service p50', 'Service p95', 'Replay max queue wait', 'Replay final drain'],
              [[item['run_id'], *[number(item[key]) for key in ('audio_seconds',
                'service_call_seconds_all_outcomes', 'service_call_real_time_factor_all_outcomes',
                'failed_or_timeout_service_seconds', 'service_call_seconds_p50_all_outcomes',
                'service_call_seconds_p95_all_outcomes')],
                number(item['serial_replay']['max_queue_wait_seconds']),
                number(item['serial_replay']['drain_seconds_after_last_audio'])]
               for item in report['processing_timing']])])
    for run, evidence in zip(report['runs'], report['collection_evidence']):
        body.append(f'<h2>{escape(run["run_id"])}</h2><details><summary>Configuration and evidence</summary>')
        body.append('<pre>' + escape(json.dumps(evidence, ensure_ascii=False, indent=2)) + '</pre></details>')
        for dimension, groups in run['groups'].items():
            body.append(f'<details><summary>By {escape(dimension)}</summary>' +
                table(['Group', 'Corpus samples', 'Scored', 'WER', 'CER', 'Term recall', 'Inference RTF'],
                    [[label, totals['corpus_sample_count'], *metric_cells(totals)]
                     for label, totals in groups.items()]) + '</details>')
        body.append('<details><summary>All sample outcomes</summary>' +
                    table(['Sample', 'Outcome'], [[r['sample_id'], r['status']] for r in run['outcomes']]) +
                    '</details>')
    body.append('<details><summary>Source provenance and scoring policy</summary><pre>' +
        escape(json.dumps({key: report[key] for key in ('corpus_sha256', 'audio_files_sha256',
            'normalization', 'unicode_version', 'source_manifest', 'excluded_sample_ids')},
            ensure_ascii=False, indent=2)) + '</pre></details>')
    body.append('<p>Checksums establish consistency, not signed authenticity. This report contains '
                'potentially private labels and provenance. The companion runs.json contains original speech.</p>')
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            'script-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            '<title>ASR comparison</title><style>body{font:16px system-ui;margin:2rem auto;'
            'padding:0 1rem;max-width:1100px;line-height:1.5}table{border-collapse:collapse;width:100%}'
            'th,td{padding:.5rem;text-align:left;border:1px solid #bbb}th{background:#eee}'
            '.scroll{overflow:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere}'
            'details{margin:1rem 0}summary{cursor:pointer}h2{margin-top:2rem}</style></head><body>' +
            ''.join(body) + '</body></html>\n')


def prepare_output(directory):
    # Check before mkdir/writing. Never replace links or an unrelated directory's files.
    if directory.exists():
        for path in directory.iterdir():
            if (path.name not in OUTPUT_NAMES and not (path.name.startswith('collection-export-') and path.suffix == '.tmp')
                    or not path.is_file() or path.is_symlink()
                    or path.stat().st_nlink != 1):
                raise ValueError('output must be a dedicated comparison directory')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)


def compare(corpus, mapping, audio_root, collections, output_directory, *, single_run=False):
    corpus = EvaluationCorpus.model_validate_json(corpus.model_dump_json())
    mapping = AudioFiles.model_validate_json(mapping.model_dump_json())
    if not (len(collections) == 1 if single_run else 2 <= len(collections) <= 8):
        raise ValueError('compare two to eight independent collections')
    files = {item.sample_id: item for item in mapping.files}
    if len(files) != len(mapping.files) or set(files) != {s.sample_id for s in corpus.samples}:
        raise ValueError('mapping must identify every sample exactly once')
    root = Path(audio_root).resolve()
    sources = [Path(p).resolve() for p in collections]
    databases = [p / 'receipts.sqlite3' for p in sources]
    if any(a == b or a.exists() and b.exists() and a.samefile(b)
           for i, a in enumerate(databases) for b in databases[i + 1:]):
        raise ValueError('duplicate source collection')
    output = Path(output_directory).resolve()
    if output.is_relative_to(root) or any(output.is_relative_to(p) or p.is_relative_to(output) for p in sources):
        raise ValueError('output must be separate from audio and collection directories')
    sizes = {s.sample_id: len(read_audio(root, files[s.sample_id], s)) for s in corpus.samples}
    runs, evidence = [], []
    for database in databases:
        run, receipt_evidence = read_collection(database, corpus, mapping, files, sizes)
        runs.append(run); evidence.append(receipt_evidence)
    combined = EvaluationRuns(runs=runs)
    raw = combined.model_dump_json() + '\n'
    if len(raw.encode('utf-8')) > MAX_INPUT_BYTES:
        raise ValueError('combined runs exceed downstream scoring input budget')
    report = evaluate(corpus, combined)
    report['audio_files_sha256'] = fingerprint(mapping)
    report['collection_evidence'] = evidence
    report['processing_timing'] = [processing_timing(corpus, run, item)
                                   for run, item in zip(runs, evidence, strict=True)]
    serialized = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    html = render_html(report)
    prepare_output(output)
    with collection_lock(output):
        # A competing process may have changed destinations before the lock was acquired.
        prepare_output(output)
        for temporary in output.glob('collection-export-*.tmp'):
            temporary.unlink()
        for name, text in (('runs.json', raw), ('report.json', serialized), ('comparison.html', html)):
            atomic_text(output / name, [text])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path); parser.add_argument('audio_files', type=Path)
    parser.add_argument('collections', nargs='+', type=Path)
    parser.add_argument('--audio-root', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        output = args.output_dir.resolve()
        if any(path.resolve().is_relative_to(output) for path in (args.corpus, args.audio_files)):
            raise ValueError('output cannot contain input manifests')
        compare(read_model(args.corpus, EvaluationCorpus), read_model(args.audio_files, AudioFiles),
                args.audio_root, args.collections, args.output_dir)
        print('comparison complete: comparison.html, report.json and private runs.json saved')
    except KeyboardInterrupt:
        parser.exit(130, 'comparison interrupted; rerun to regenerate exports\n')
    except Exception:  # noqa: BLE001 - do not expose private paths or evidence at the CLI boundary.
        parser.exit(2, 'comparison failed: invalid, incomplete, oversized or busy evidence/output\n')


if __name__ == '__main__':
    main()

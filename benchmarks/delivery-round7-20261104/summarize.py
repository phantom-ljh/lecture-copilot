"""Derive both short-run summaries from the saved request receipts."""
import json
from pathlib import Path

out = Path(__file__).resolve().parent
rows = []
for policy in ('strict', 'bounded'):
    report = json.loads((out / f'{policy}.json').read_text())
    resources = json.loads((out / f'{policy}-resources.json').read_text())
    cadence = report['preview_arrival_cadence']
    english = cadence['changed_english_payload']
    chinese = cadence['changed_chinese_payload']
    rows.append({
        'policy': policy,
        'wait_budget_seconds': report['preview_formal_wait_seconds'],
        'status': report['status'],
        'audio_sha256': report['hashes']['audio'],
        'planned_previews': cadence['planned_attempts'],
        'preview_outcomes': cadence['outcome_counts'],
        'english_gap_p95': english['successful_arrival_gap_seconds']['p95'],
        'chinese_gap_p95': chinese['successful_arrival_gap_seconds']['p95'],
        'max_english_gap': english['max_update_free_seconds_during_capture'],
        'max_chinese_gap': chinese['max_update_free_seconds_during_capture'],
        'maximum_pending': report.get('maximum_pending_formal_chunks'),
        'formal_archived': report.get('archived_transcripts'),
        'translations_archived': report.get('archived_translations'),
        'verified_reopen': report.get('reopen_after_server_restart_verified'),
        'wall_and_drain': report.get('wall_clock_replay_and_drain_seconds'),
        'publisher_wer': report.get('publisher_caption_global_wer', {}).get('error_rate'),
        'peak_rss_sum_bytes': resources.get('peak_sampled_rss_sum_bytes'),
        'average_cpu_cores': resources.get('average_cpu_cores'),
    })
assert rows[0]['audio_sha256'] == rows[1]['audio_sha256']
summary = {'unique_source_seconds': 90, 'source_offset_seconds': 300,
           'sequential_native_http_runs': 2, 'rows': rows}
(out / 'comparison.json').write_text(json.dumps(summary, indent=2) + '\n')
print(json.dumps(rows, indent=2))

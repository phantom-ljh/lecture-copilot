import copy
import json
import subprocess
import sys

import pytest

from tools.analyze_live_cadence import analyze, stage_summary


def receipt():
    return {'scope': 'native_wall_clock_capture_and_preview_loopback_http',
            'unique_audio_seconds': 15, 'status': 'completed',
            'wall_clock_replay_and_drain_seconds': 20,
            'items': [
                {'kind': 'preview', 'end_seconds': 3, 'status': 'client_busy'},
                {'kind': 'preview', 'end_seconds': 6, 'status': 'completed',
                 'schedule_lag_seconds': 1, 'english_first_frame_seconds': 1,
                 'bilingual_completed_seconds': 2, 'source_binding_valid': True},
                {'kind': 'preview', 'end_seconds': 9, 'status': 'server_busy'},
                {'kind': 'preview', 'end_seconds': 12, 'status': 'failed',
                 'schedule_lag_seconds': 0, 'english_first_frame_seconds': 1,
                 'english_source_binding_valid': True},
                {'kind': 'preview', 'end_seconds': 15, 'status': 'failed'}]}


def test_all_attempts_partial_english_and_capture_boundaries_are_counted():
    source = receipt()
    original = copy.deepcopy(source)
    result = analyze(source)
    assert source == original
    assert result['planned_attempts'] == result['recorded_attempts'] == 5
    assert result['all_scheduled_attempts_recorded']
    assert result['outcome_counts'] == {'client_busy': 1, 'completed': 1, 'server_busy': 1, 'failed': 2}
    assert result['english']['verified_arrivals'] == 2
    assert result['english']['successful_arrival_gap_seconds']['mean'] == 5
    assert result['english']['max_update_free_seconds_during_capture'] == 8
    assert result['bilingual']['verified_arrivals'] == 1
    assert result['bilingual']['successful_arrival_gap_seconds']['mean'] is None
    assert result['bilingual']['max_update_free_seconds_during_capture'] == 9
    assert result['failed_attempts_without_preserved_english'] == 1
    assert result['completion_after_english_seconds']['mean'] == 1
    assert not result['release_ready_verified'] and not result['new_native_inference_measured']


def test_no_success_and_drain_only_arrivals_do_not_hide_recording_without_updates():
    assert stage_summary([], 15)['max_update_free_seconds_during_capture'] == 15
    assert stage_summary([18, 19], 15)['max_update_free_seconds_during_capture'] == 15
    assert stage_summary([18, 19], 15)['arrivals_during_capture'] == 0
    assert stage_summary([2, 14], 15)['max_update_free_seconds_during_capture'] == 12


def test_incomplete_receipts_report_missing_attempts_without_invented_zero_latency():
    source = receipt()
    source['status'] = 'incomplete'
    source['items'] = source['items'][:1]
    result = analyze(source)
    assert result['missing_attempts'] == 4
    assert not result['all_scheduled_attempts_recorded']
    assert result['english']['successful_arrival_gap_seconds']['count'] == 0
    assert result['english']['first_arrival_from_capture_start_seconds'] is None


@pytest.mark.parametrize('damage', ['duplicate', 'nan', 'infinite', 'negative', 'boolean',
                                   'unverified', 'reversed', 'beyond_drain', 'unknown_status'])
def test_malformed_or_unverified_observations_are_rejected(damage):
    source = receipt()
    item = source['items'][1]
    if damage == 'duplicate':
        source['items'].append(copy.deepcopy(item))
    elif damage in ('nan', 'infinite', 'negative', 'boolean'):
        item['english_first_frame_seconds'] = {'nan': float('nan'), 'infinite': float('inf'),
                                             'negative': -1, 'boolean': True}[damage]
    elif damage == 'unverified':
        item['source_binding_valid'] = False
    elif damage == 'reversed':
        item['bilingual_completed_seconds'] = .5
    elif damage == 'beyond_drain':
        item['bilingual_completed_seconds'] = 14
    else:
        item['status'] = 'invented'
    with pytest.raises(ValueError):
        analyze(source)


def test_cli_preserves_source_and_existing_output_and_omits_private_payloads(tmp_path):
    source = receipt()
    source['PRIVATE KEY'] = 'PRIVATE TRANSCRIPT'
    src, dest = tmp_path / 'receipt.json', tmp_path / 'analysis.json'
    src.write_text(json.dumps(source))
    before = src.read_bytes()
    cmd = [sys.executable, '-m', 'tools.analyze_live_cadence', str(src), '--output', str(dest)]
    run = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=10)
    assert run.returncode == 0
    assert 'PRIVATE' not in dest.read_text() + run.stdout + run.stderr
    saved = dest.read_bytes()
    assert subprocess.run(cmd, check=False, capture_output=True, timeout=10).returncode == 2
    assert dest.read_bytes() == saved and src.read_bytes() == before
    src.write_text('{"PRIVATE":"SPEECH","PRIVATE":2}')
    dest.unlink()
    run = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=10)
    assert run.returncode == 2 and not dest.exists()
    assert 'PRIVATE' not in run.stdout + run.stderr


def test_saved_baseline_reconstructs_known_cadence_without_new_inference():
    from pathlib import Path
    source = json.loads(Path('benchmarks/preview-cadence-20261018/pipeline-preview-zero-300s.json').read_text())
    result = analyze(source)
    assert result['recorded_attempts'] == 100
    assert result['bilingual']['verified_arrivals'] == 33
    assert result['bilingual']['successful_arrival_gap_seconds']['mean'] == pytest.approx(9.325, abs=.001)


def test_changed_text_excludes_duplicate_empty_and_unknown_payloads_in_arrival_order():
    import hashlib

    from tools.analyze_live_cadence import changed_content_summary
    a, b = hashlib.sha256(b'a').hexdigest(), hashlib.sha256(b'b').hexdigest()
    empty = hashlib.sha256(b'').hexdigest()
    result = changed_content_summary([(12, b), (2, a), (4, a), (6, empty), (8, None), (10, a)], 15)
    assert result['verified_arrivals'] == 2
    assert result['duplicate_frames'] == 2
    assert result['empty_frames'] == result['unknown_fingerprint_frames'] == 1
    assert result['successful_arrival_gap_seconds']['max'] == 10
    assert result['max_update_free_seconds_during_capture'] == 10


def test_missing_hashes_do_not_invent_effective_updates_and_partial_english_is_retained():
    import hashlib
    source = receipt()
    result = analyze(source)
    assert result['changed_english_payload']['verified_arrivals'] == 0
    assert result['changed_english_payload']['unknown_fingerprint_frames'] == 2
    source['items'][3]['english_transcript_sha256'] = hashlib.sha256(b'partial').hexdigest()
    result = analyze(source)
    assert result['changed_english_payload']['verified_arrivals'] == 1
    assert result['changed_chinese_payload']['verified_arrivals'] == 0


def test_hourly_report_retains_all_1200_scheduled_attempts_and_drain_arrivals():
    source = {'scope': 'native_wall_clock_capture_and_preview_loopback_http',
              'unique_audio_seconds': 3600, 'status': 'completed',
              'wall_clock_replay_and_drain_seconds': 3605,
              'items': [{'kind': 'preview', 'end_seconds': end, 'status': 'server_busy'}
                        for end in range(3, 3601, 3)]}
    source['items'][-1] = {'kind': 'preview', 'end_seconds': 3600, 'status': 'completed',
        'schedule_lag_seconds': 0, 'english_first_frame_seconds': 1,
        'bilingual_completed_seconds': 2, 'source_binding_valid': True}
    result = analyze(source)
    assert result['planned_attempts'] == result['recorded_attempts'] == 1200
    assert result['all_scheduled_attempts_recorded']
    assert result['english']['max_update_free_seconds_during_capture'] == 3600
    assert result['english']['first_arrival_from_capture_start_seconds'] == 3601

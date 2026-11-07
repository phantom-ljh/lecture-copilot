from types import SimpleNamespace

import pytest

from tools.benchmark_encoder_reuse import AuditService, add_audit


class Segment:
    def model_dump(self):
        return {'start_seconds': 0.0, 'end_seconds': 1.0, 'text': 'private fixture'}


def test_audit_excludes_warmup_and_exports_counts_hashes_without_text():
    native = SimpleNamespace(transcribe=lambda *args: SimpleNamespace(
        raw_text='private fixture', segments=[Segment()]))
    services = {p: AuditService(native) for p in ('original', 'reuse')}
    for service in services.values():
        service.transcribe('warmup.wav', b'', 'en')
        assert service.attempts == 0 and service.words == {}
        service.transcribe('paired.wav', b'', 'en')
    report = {'status': 'completed', 'sequences': [0], 'items': [
        {p: {'status': 'completed'} for p in services}]}
    add_audit(report, services, SimpleNamespace(references=[['private', 'fixture']]))
    assert report['paired_identical_segments'] == 1
    assert report['contiguous_caption_scores']['reuse']['counts']['reference_units'] == 2
    assert report['contiguous_caption_scores']['reuse']['word_error_rate'] == 0
    assert 'private' not in str(report) and 'fixture' not in str(report)


@pytest.mark.parametrize('status,sequences', [('failed', [0]), ('completed', [0, 2])])
def test_incomplete_or_gapped_windows_do_not_claim_contiguous_accuracy(status, sequences):
    hashes = dict.fromkeys(range(len(sequences)), 'a' * 64) if status == 'completed' else {}
    services = {p: SimpleNamespace(segment_hashes=hashes) for p in ('original', 'reuse')}
    report = {'status': status, 'sequences': sequences, 'items': [
        {p: {'status': 'completed' if status == 'completed' else 'failed'} for p in services}
        for _ in sequences]}
    add_audit(report, services, None)
    assert report['paired_identical_segments'] == (len(sequences) if status == 'completed' else 0)
    assert 'contiguous_caption_scores' not in report


def test_audit_preserves_custom_decode_policy_names():
    policies = ('timestamped', 'text_only')
    services = {p: SimpleNamespace(segment_hashes={0: 'a' * 64}, words={0: ['one']})
                for p in policies}
    report = {'status': 'completed', 'sequences': [0], 'items': [
        {p: {'status': 'completed'} for p in policies}]}
    add_audit(report, services, SimpleNamespace(references=[['one']]), policies=policies)
    assert report['paired_identical_segments'] == 1
    assert set(report['contiguous_caption_scores']) == set(policies)

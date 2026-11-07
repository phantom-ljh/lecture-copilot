import hashlib
import json
from types import SimpleNamespace

import pytest

from lecture_copilot.asr.caption_corpus import Cue
from lecture_copilot.classroom_benchmark import wav_chunk
from lecture_copilot.classroom_caption_reference import CaptionReference, ScoringASR, load


class ASR:
    def __init__(self, text='private text', error=None):
        self.text, self.error = text, error

    def transcribe(self, filename, data, language):
        if self.error:
            raise self.error
        return SimpleNamespace(raw_text=self.text, language=language)


def test_half_open_midpoint_assignment_preserves_crossing_cues_and_tail():
    cues = [Cue(0, 10, 'private text'), Cue(14, 16, 'boundary'), Cue(25, 31, 'tail')]
    reference = CaptionReference(cues, 31 * 16000, 15)
    assert [i['caption_cues'] for i in reference.items] == [1, 2, 0]
    assert [i['boundary_crossing_cues'] for i in reference.items] == [0, 2, 0]
    service = ScoringASR(ASR(), reference)
    service.transcribe('benchmark.wav', wav_chunk(b'\0\0' * (15 * 16000)), 'en')
    report = reference.snapshot()
    assert report['scored_chunks'] == 1
    assert report['segmented_word_error_rate'] == 0
    assert report['counts']['reference_units'] == 2
    assert 'private text' not in json.dumps(report)
    assert not report['personally_audio_reviewed']
    assert not report['translation_quality_verified']


def test_empty_reference_counts_insertions_without_fake_rate():
    reference = CaptionReference([Cue(16, 30, 'later')], 30 * 16000, 15)
    ScoringASR(ASR(), reference).transcribe('benchmark.wav', wav_chunk(b'\0\0' * 240000), 'en')
    report = reference.snapshot()
    assert report['counts']['insertions'] == 2
    assert report['segmented_word_error_rate'] is None


def test_failure_is_explicit_and_unattempted_windows_are_not_scored():
    reference = CaptionReference([Cue(0, 30, 'original')], 30 * 16000, 15)
    with pytest.raises(RuntimeError):
        ScoringASR(ASR(error=RuntimeError('private/path')), reference).transcribe(
            'benchmark.wav', wav_chunk(b'\0\0' * 240000), 'en')
    report = reference.snapshot()
    assert report['failed_chunks'] == 1 and report['scored_chunks'] == 0
    assert report['chunks'][1]['status'] == 'not_attempted'
    assert 'private/path' not in json.dumps(report)


@pytest.mark.parametrize('frames,seconds,offset', [
    (3601 * 16000, 15, 0), (30 * 16000, 5, 0), (30 * 16000, 15, -1),
    (30 * 16000, 15, float('nan')), (30 * 16000, 15, 1),
])
def test_invalid_timeline_and_budgets_rejected(frames, seconds, offset):
    with pytest.raises(ValueError):
        CaptionReference([Cue(0, 30, 'original')], frames, seconds, offset)


def test_input_hash_binding_and_source_attribution(tmp_path):
    from pathlib import Path
    source = json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture1.json').read_text())
    data = b'WEBVTT\n\n00:00:00.000 --> 00:00:30.000\nprivate text\n'
    source['captions_sha256'] = hashlib.sha256(data).hexdigest()
    captions, manifest = tmp_path / 'captions.vtt', tmp_path / 'source.json'
    captions.write_bytes(data)
    manifest.write_text(json.dumps(source))
    reference = load(captions, manifest, 30 * 16000, 15)
    assert reference.source['source_id'] == source['source_id']
    assert not reference.source['media_hash_verified_by_replay']
    captions.write_bytes(data + b'\n')
    with pytest.raises(ValueError, match='hash mismatch'):
        load(captions, manifest, 30 * 16000, 15)


def test_frame_mismatch_cannot_score_or_advance():
    reference = CaptionReference([Cue(0, 30, 'original')], 30 * 16000, 15)
    with pytest.raises(ValueError, match='window mismatch'):
        ScoringASR(ASR(), reference).transcribe('benchmark.wav', wav_chunk(b'\0\0'), 'en')
    assert reference.attempts == 0


def test_natural_one_hour_has_360_bounded_windows():
    cues = [Cue(i, i + 10, 'original') for i in range(0, 3600, 10)]
    reference = CaptionReference(cues, 3600 * 16000, 10)
    service = ScoringASR(ASR('original'), reference)
    for _ in range(360):
        service.transcribe('benchmark.wav', wav_chunk(b'\0\0' * 160000), 'en')
    report = reference.snapshot()
    assert report['expected_chunks'] == report['scored_chunks'] == 360
    assert report['segmented_word_error_rate'] == 0
    with pytest.raises(ValueError, match='unexpected replay'):
        service.transcribe('benchmark.wav', wav_chunk(b'\0\0' * 160000), 'en')


def test_cli_caption_scoring_cleanup_binding_and_invalid_pairs(tmp_path, monkeypatch):
    from pathlib import Path

    from lecture_copilot import classroom_benchmark as benchmark
    from lecture_copilot import profile, setup_checks
    from lecture_copilot.config import Settings
    monkeypatch.setattr(profile, 'apply', lambda *a: (Settings(), None))
    monkeypatch.setattr(setup_checks, 'build_report', lambda c: SimpleNamespace(components=[
        SimpleNamespace(id=s, available=True, issues=[]) for s in ('asr', 'translation')]))
    closed = []

    def factory(config, stack):
        stack.callback(lambda: closed.append('asr'))
        stack.callback(lambda: closed.append('translation'))
        return ASR(), SimpleNamespace(translate=lambda text: SimpleNamespace(source_text=text))

    monkeypatch.setattr(benchmark, 'services', factory)
    data = b'WEBVTT\n\n00:00:00.000 --> 00:00:15.000\nprivate text\n'
    source = json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture1.json').read_text())
    source['captions_sha256'] = hashlib.sha256(data).hexdigest()
    captions, manifest = tmp_path / 'caption.vtt', tmp_path / 'source.json'
    captions.write_bytes(data)
    manifest.write_text(json.dumps(source))
    audio, output = tmp_path / 'audio.wav', tmp_path / 'out.json'
    audio.write_bytes(wav_chunk(b'\0\0' * 240000))
    base = ['--profile', 'profile.json', '--audio', str(audio), '--output', str(output)]
    flags = ['--captions', str(captions), '--caption-source', str(manifest)]
    assert benchmark.main(base + flags) == 0
    report = json.loads(output.read_text())
    assert report['caption_comparison']['segmented_word_error_rate'] == 0
    assert report['caption_comparison']['source']['replay_audio_sha256'] == hashlib.sha256(audio.read_bytes()).hexdigest()
    assert closed == ['translation', 'asr']
    assert 'private text' not in json.dumps(report)
    for extra in [['--repeat', '2'], ['--caption-offset', 'nan']]:
        assert benchmark.main(base + flags + extra) == 2
    assert benchmark.main(base + ['--captions', str(captions)]) == 2


def test_interrupt_is_not_success_and_snapshot_is_isolated():
    reference = CaptionReference([Cue(0, 30, 'private text')], 30 * 16000, 15)
    with pytest.raises(KeyboardInterrupt):
        ScoringASR(ASR(error=KeyboardInterrupt()), reference).transcribe(
            'benchmark.wav', wav_chunk(b'\0\0' * 240000), 'en')
    report = reference.snapshot()
    assert report['interrupted_chunks'] == 1 and report['scored_chunks'] == 0
    report['chunks'][0]['status'] = 'completed'
    assert reference.snapshot()['chunks'][0]['status'] == 'interrupted'

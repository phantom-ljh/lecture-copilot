import hashlib
import json
from uuid import UUID

import pytest

from lecture_copilot.asr.collect import AudioFiles
from lecture_copilot.asr.evaluation import EvaluationCorpus
from lecture_copilot.asr.models import ASRDecodingHints, TranscriptionResult, TranscriptSegment
from lecture_copilot.classroom_benchmark import wav_chunk
from tools.benchmark_domain_asr import run


def fixture(tmp_path):
    samples, files = [], []
    for index in range(2):
        key = str(index)
        content = wav_chunk(bytes([index, 0]) * 16000)
        (tmp_path / (key + '.wav')).write_bytes(content)
        samples.append({'sample_id': key, 'audio_sha256': hashlib.sha256(content).hexdigest(),
                            'duration_seconds': 1.0, 'reference': 'PRIVATE REFERENCE',
                            'accent': 'synthetic', 'subject': 'physics', 'speaker_id': key,
                            'provenance': {'dataset': 'fixture', 'item': key, 'permission_note': 'invented'}})
        files.append({'sample_id': key, 'path': key + '.wav'})
    recipe = ASRDecodingHints.model_validate({
        'course': {'course_id': str(UUID(int=1)), 'course_version': 1, 'course_name': 'independent title',
                    'content_fingerprint': 'a' * 64},
        'phrases': [{'text': 'independent title', 'category': 'glossary', 'item_index': 0}],
        'prompt_sha256': hashlib.sha256(b'independent title').hexdigest()})
    return (EvaluationCorpus(corpus_id='fixture', evidence_kind='synthetic', samples=samples),
            AudioFiles(files=files), {s['sample_id']: recipe.model_dump(mode='json') for s in samples})


class Provider:
    def __init__(self, name, calls):
        self.model_name = name
        self.model_sha256 = hashlib.sha256(name.encode()).hexdigest()
        self.beam_size = 3
        self.temperature_zero = True
        self.short_text_decode = True
        self.cpu_threads = 2
        self.calls = calls

    def warmup(self):
        self.calls.append(('warmup', self.model_name))

    def transcribe(self, path, source, duration, language, *, decoding_hints):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == source.sha256
        self.calls.append((path.stem, self.model_name, decoding_hints))
        return TranscriptionResult(source=source, duration_seconds=duration, language=language,
                                   engine='fixture', engine_version='1', model_name=self.model_name,
                                   model_sha256=self.model_sha256, inference_seconds=0.25,
                                   raw_text='PRIVATE OUTPUT',
                                   segments=[TranscriptSegment(start_seconds=0, end_seconds=1,
                                                               text='PRIVATE OUTPUT')],
                                   decoding_hints=decoding_hints)


def providers(calls):
    return {key: Provider(key, calls) for key in ('baseline', 'candidate', 'hinted', 'formal')}


def test_paired_domain_order_hints_separation_and_private_report(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    calls = []
    report, receipts = run(corpus, files, tmp_path, providers(calls), hints)
    assert [x['role'] for x in report['items']] == [
        'baseline', 'candidate', 'hinted', 'formal', 'candidate', 'hinted', 'formal', 'baseline']
    assert len(calls) == 12
    for key, role, recipe in calls[4:]:
        assert (recipe is not None) == (role == 'hinted')
        assert key in ('0', '1')
    text = json.dumps(report)
    assert 'PRIVATE REFERENCE' not in text and 'PRIVATE OUTPUT' not in text
    assert 'PRIVATE OUTPUT' in receipts.model_dump_json()
    assert report['complete_comparison'] is True
    assert report['release_approved'] is False
    assert report['reference_used_as_decoding_hints'] is False


@pytest.mark.parametrize('damage', ['hash', 'mapping', 'hints', 'duration'])
def test_incomplete_or_modified_inputs_rejected_before_warmup(tmp_path, damage):
    corpus, files, hints = fixture(tmp_path)
    if damage == 'hash':
        (tmp_path / '0.wav').write_bytes(wav_chunk(b'\1\1' * 16000))
    elif damage == 'mapping':
        files = files.model_copy(update={'files': files.files[:1]})
    elif damage == 'hints':
        del hints['0']
    else:
        corpus.samples[0].duration_seconds = 16.0
    calls = []
    with pytest.raises(ValueError):
        run(corpus, files, tmp_path, providers(calls), hints)
    assert calls == []


def test_changed_hint_receipt_cannot_be_published_as_success(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    models = providers([])
    original = models['hinted'].transcribe

    def corrupt(*args, **kwargs):
        return original(*args, **kwargs).model_copy(update={'decoding_hints': None})

    models['hinted'].transcribe = corrupt
    with pytest.raises(ValueError, match='hint recipe'):
        run(corpus, files, tmp_path, models, hints)


def test_model_failure_never_returns_completed_comparison(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    models = providers([])
    models['candidate'].transcribe = lambda *args, **kwargs: (_ for _ in ()).throw(
        TimeoutError('native trial timeout'))
    retained = []
    with pytest.raises(TimeoutError):
        run(corpus, files, tmp_path, models, hints,
            lambda row, result: retained.append((row, result)))
    assert len(retained) == 1 and retained[0][0]['role'] == 'baseline'


def test_verified_audio_is_staged_before_models_can_change_originals(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    models = providers([])

    def mutate():
        (tmp_path / '0.wav').write_bytes(b'changed during warmup')

    models['baseline'].warmup = mutate
    report, _ = run(corpus, files, tmp_path, models, hints)
    assert report['complete_comparison']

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
    engine = "fixture"
    engine_version = "1"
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


def test_explicit_two_role_pair_and_multiple_hint_roles(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    calls = []
    models = {name: Provider(name, calls) for name in ('unhinted', 'glossary', 'title')}
    report, runs = run(corpus, files, tmp_path, models, hints,
                       hinted_roles={'glossary', 'title'})
    assert report['hinted_roles'] == ['glossary', 'title']
    assert report['order_policy'] == 'rotate-3-roles-per-sample'
    assert [r['role'] for r in report['items']] == [
        'unhinted', 'glossary', 'title', 'glossary', 'title', 'unhinted']
    for _, role, recipe in calls[3:]:
        assert (recipe is not None) == (role != 'unhinted')
    assert all(json.loads(r.configuration_note)['per_sample_hints'] == (r.run_id != 'unhinted')
               for r in runs.runs)
    report, _ = run(corpus, files, tmp_path,
                    {k: models[k] for k in ('unhinted', 'glossary')}, hints,
                    hinted_roles={'glossary'})
    assert report['complete_comparison'] and len(report['items']) == 4


@pytest.mark.parametrize('damage', ['unknown_role', 'bad_role', 'bad_identity'])
def test_role_and_identity_errors_fail_before_warmup(tmp_path, damage):
    corpus, files, hints = fixture(tmp_path)
    calls = []
    models = providers(calls)
    roles = {'hinted'}
    if damage == 'unknown_role':
        roles = {'missing'}
    elif damage == 'bad_role':
        models['../private'] = models.pop('formal')
    else:
        models['hinted'].engine_version = ''
    with pytest.raises(ValueError):
        run(corpus, files, tmp_path, models, hints, hinted_roles=roles)
    assert calls == []


@pytest.mark.parametrize('failure,status,code', [
    ('hints', 'failed', 'unsupported_hints'), ('timeout', 'timeout', 'timeout'),
    ('unavailable', 'failed', 'unavailable'), ('failed', 'failed', 'failed'),
])
def test_typed_failures_preserve_all_denominators_without_scoring_failed_text(
        tmp_path, failure, status, code):
    from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable
    from lecture_copilot.asr.hint_policy import ASRHintsUnsupported

    errors = {'hints': ASRHintsUnsupported, 'timeout': ASRTimeout,
              'unavailable': ASRUnavailable, 'failed': ASRFailed}
    corpus, files, hints = fixture(tmp_path)
    models = providers([])

    def fail(*args, **kwargs):
        raise errors[failure]('PRIVATE DIAGNOSTIC with transcript and path')

    models['hinted'].transcribe = fail
    journal = []
    report, runs = run(corpus, files, tmp_path, models, hints,
                       lambda row, result: journal.append((row, result)))
    assert len(journal) == len(report['items']) == 8
    failed = [row for row in report['items'] if row['role'] == 'hinted']
    assert all(r['status'] == status and r['failure_code'] == code for r in failed)
    assert all(r['transcript_sha256'] is None and r['native_seconds'] is None for r in failed)
    assert all(result is None for row, result in journal if row['role'] == 'hinted')
    assert all(p.status == status and p.raw_text is None for p in runs.runs[2].predictions)
    assert not report['complete_comparison'] and report['common_sample_ids'] == []
    assert all(r['coverage']['total'] == 2 for r in report['runs'])
    assert all(r['common_totals']['wer']['error_rate'] is None for r in report['runs'])
    assert 'PRIVATE DIAGNOSTIC' not in json.dumps(report) + runs.model_dump_json()


def test_all_roles_fail_without_inventing_engine_identity_or_zero_wer(tmp_path):
    from lecture_copilot.asr.audio import ASRUnavailable

    corpus, files, hints = fixture(tmp_path)
    models = providers([])

    def fail(*args, **kwargs):
        raise ASRUnavailable('private')

    for model in models.values():
        model.transcribe = fail
    report, runs = run(corpus, files, tmp_path, models, hints)
    assert not report['complete_comparison']
    assert all(r['coverage']['failed'] == 2 for r in report['runs'])
    assert all(r.engine == 'fixture' and r.engine_version == '1' for r in runs.runs)


def test_cli_persists_rejected_receipts_and_selects_formal_hint_model(tmp_path, monkeypatch):
    from lecture_copilot.asr.hint_policy import ASRHintsUnsupported
    from tools import benchmark_domain_asr as module

    corpus, files, hints = fixture(tmp_path)
    for name, value in [('corpus', corpus.model_dump(mode='json')),
                        ('files', files.model_dump(mode='json')), ('hints', hints)]:
        (tmp_path / (name + '.json')).write_text(json.dumps(value))

    class RejectHints(Provider):
        def transcribe(self, *args, decoding_hints=None):
            if decoding_hints is not None:
                raise ASRHintsUnsupported('PRIVATE CLI ERROR')
            return super().transcribe(*args, decoding_hints=decoding_hints)

    def factory(path, **options):
        return RejectHints(path.name + str(options['beam_size']), [])

    monkeypatch.setattr(module, 'FasterWhisperProvider', factory)
    monkeypatch.setattr('sys.argv', ['trial', '--corpus', str(tmp_path / 'corpus.json'),
        '--audio-files', str(tmp_path / 'files.json'), '--hints', str(tmp_path / 'hints.json'),
        '--audio-root', str(tmp_path), '--baseline', str(tmp_path / 'small'),
        '--candidate', str(tmp_path / 'base'), '--output', str(tmp_path / 'output')])
    module.main()
    output = tmp_path / 'output'
    report = json.loads((output / 'report.json').read_text())
    runs = json.loads((output / 'private-runs.json').read_text())['runs']
    journal = [json.loads(line) for line in (output / 'private-receipts.jsonl').read_text().splitlines()]
    assert len(journal) == 8
    assert all(x['result'] is None for x in journal if x['measurement']['role'] == 'hinted')
    assert runs[2]['model_name'] == runs[3]['model_name'] == 'small5'
    assert not report['complete_comparison']
    assert 'PRIVATE CLI ERROR' not in (output / 'private-receipts.jsonl').read_text()


def test_distinct_role_recipes_are_measured_and_fingerprinted(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    scoped = {key: {**value, 'phrases': [{'text': 'specific topic',
              'category': 'glossary', 'item_index': 4}],
              'prompt_sha256': hashlib.sha256(b'specific topic').hexdigest()}
              for key, value in hints.items()}
    calls = []
    models = {name: Provider(name, calls) for name in ['plain', 'generic', 'scoped']}
    report, _ = run(corpus, files, tmp_path, models, hints,
                    hinted_roles={'generic', 'scoped'},
                    role_hints={'generic': hints, 'scoped': scoped})
    for sample, role, recipe in calls[3:]:
        assert (recipe.prompt if recipe else None) == (
            'independent title' if role == 'generic' else 'specific topic' if role == 'scoped'
            else None)
        if recipe:
            from lecture_copilot.asr.evaluation import fingerprint
            assert report['role_hint_recipes_sha256'][role][sample] == fingerprint(recipe)
    assert report['role_hint_recipes_sha256']['generic'] != report['role_hint_recipes_sha256']['scoped']


@pytest.mark.parametrize('damage', ['missing_role', 'extra_role', 'missing_sample', 'invalid_recipe'])
def test_role_recipes_fail_before_any_warmup(tmp_path, damage):
    corpus, files, hints = fixture(tmp_path)
    role_hints = {'generic': dict(hints), 'scoped': dict(hints)}
    if damage == 'missing_role':
        del role_hints['scoped']
    elif damage == 'extra_role':
        role_hints['plain'] = hints
    elif damage == 'missing_sample':
        del role_hints['scoped']['0']
    else:
        role_hints['scoped']['0'] = {**hints['0'], 'prompt_sha256': '0' * 64}
    calls = []
    models = {name: Provider(name, calls) for name in ['plain', 'generic', 'scoped']}
    with pytest.raises(ValueError):
        run(corpus, files, tmp_path, models, hints, hinted_roles={'generic', 'scoped'},
            role_hints=role_hints)
    assert calls == []


def test_provider_cannot_mutate_the_expected_hint_recipe_in_place(tmp_path):
    corpus, files, hints = fixture(tmp_path)
    models = providers([])
    original = models['hinted'].transcribe

    def mutate(*args, decoding_hints, **kwargs):
        decoding_hints.phrases[0].text = 'different prompt'
        decoding_hints.prompt_sha256 = hashlib.sha256(b'different prompt').hexdigest()
        return original(*args, decoding_hints=decoding_hints, **kwargs)

    models['hinted'].transcribe = mutate
    with pytest.raises(ValueError, match='hint recipe'):
        run(corpus, files, tmp_path, models, hints)
    assert hints['0']['phrases'][0]['text'] == 'independent title'

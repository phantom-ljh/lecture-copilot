import json
from types import SimpleNamespace

import pytest
from test_translation import result_data

from lecture_copilot.translation.madlad_candidate import (
    MadladCandidateProvider,
    MadladCandidateResult,
    MadladCandidateService,
    validate_config,
)
from lecture_copilot.translation.models import TranslationResult, TranslationUnavailable
from lecture_copilot.translation.provider import DecodeLimitReached


def fake_provider(output):
    provider = object.__new__(MadladCandidateProvider)
    calls = []
    provider.source = provider.target = SimpleNamespace(
        encode=lambda text, out_type: calls.append(('encode', text)) or ['SOURCE'],
        decode=lambda tokens: ''.join(tokens),
    )
    def translate_batch(tokens, **kwargs):
        calls.append(('translate', tokens, kwargs))
        return [SimpleNamespace(hypotheses=[output])]
    provider.translator = SimpleNamespace(translate_batch=translate_batch)
    provider.engine_version = 'fixture'
    provider.model_sha256 = 'a' * 64
    provider.tokenizer_sha256 = 'b' * 64
    return provider, calls


def test_explicit_language_prefix_and_candidate_identity():
    provider, calls = fake_provider(['中文', '</s>'])
    result = provider.translate('Hello.')
    assert result.source_text == 'Hello.' and result.translated_text == '中文'
    assert result.target_language == 'zh' and result.engine == 'ctranslate2-t5'
    assert ('encode', '<2zh> Hello.') in calls
    assert calls[-1] == ('translate', [['SOURCE', '</s>']], {
        'beam_size': 2, 'max_input_length': 0, 'max_decoding_length': 256,
        'return_end_token': True,
    })
    assert MadladCandidateResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValueError):
        TranslationResult.model_validate_json(result.model_dump_json())
    with pytest.raises(ValueError):
        MadladCandidateResult.model_validate_json(
            TranslationResult.model_validate(result_data()).model_dump_json())


@pytest.mark.parametrize('output', [[], ['partial']])
def test_truncated_native_output_rejected(output):
    provider, _ = fake_provider(output)
    with pytest.raises(DecodeLimitReached):
        provider._decode('Hello.')


def test_empty_translation_rejected():
    provider, _ = fake_provider(['</s>'])
    with pytest.raises(ValueError):
        provider.translate('Hello.')


@pytest.mark.parametrize('change', [{}, {'add_source_eos': True},
                                    {'decoder_start_token': '<s>'}, {'eos_token': 'wrong'}])
def test_token_configuration_checked(tmp_path, change):
    config = {'add_source_bos': False, 'add_source_eos': False,
              'decoder_start_token': '<unk>', 'eos_token': '</s>'}
    config.update(change)
    (tmp_path / 'config.json').write_text(json.dumps(config))
    (tmp_path / 'shared_vocabulary.json').write_text(json.dumps(['<2zh>', '</s>', '<unk>']))
    if change:
        with pytest.raises(TranslationUnavailable):
            validate_config(tmp_path)
    else:
        validate_config(tmp_path)


def test_missing_vocabulary_language_rejected(tmp_path):
    (tmp_path / 'config.json').write_text('{}')
    (tmp_path / 'shared_vocabulary.json').write_text('[]')
    with pytest.raises(TranslationUnavailable):
        validate_config(tmp_path)


def test_service_revalidates_candidate_identity(tmp_path, monkeypatch):
    service = MadladCandidateService(tmp_path)
    monkeypatch.setattr(service, 'is_available', lambda: True)
    def worker(directory):
        result = MadladCandidateResult.model_validate(result_data('Hello.'))
        (directory / 'result.json').write_text(result.model_dump_json())
    monkeypatch.setattr(service, '_run_worker', worker)
    try:
        assert isinstance(service.translate('Hello.'), MadladCandidateResult)
    finally:
        service.close()

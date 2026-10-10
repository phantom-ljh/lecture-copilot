from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from lecture_copilot.translation.models import TranslationChunk, TranslationFailed
from lecture_copilot.translation.provider import MarianTranslationProvider, recovery_parts


def provider(decode):
    value = object.__new__(MarianTranslationProvider)
    value.source = SimpleNamespace(encode=lambda text, out_type: [text])
    value.target = SimpleNamespace(decode=lambda tokens: ''.join(tokens))
    value.engine_version = 'fixture'
    value.model_sha256 = 'a' * 64
    value.tokenizer_sha256 = 'b' * 64
    value.translator = SimpleNamespace(translate_batch=decode)
    return value


def native(text):
    return [SimpleNamespace(hypotheses=[text])]


def test_failed_full_decode_is_discarded_and_one_exact_clause_recovery_succeeds():
    source = ' A long sentence,\twith a second clause.\n Next sentence. '
    calls = []

    def decode(inputs, **options):
        calls.append((inputs, options))
        return native(['REJECTED'] * 256 if len(calls) == 1 else ['完整子句', '</s>'])

    result = provider(decode).translate(source)
    assert result.source_text == ''.join(c.source_text for c in result.chunks) == source
    assert [c.source_text for c in result.chunks] == [
        ' A long sentence,\t', 'with a second clause.\n ', 'Next sentence. ']
    assert result.translated_text == '完整子句\n完整子句\n完整子句'
    assert 'REJECTED' not in result.model_dump_json()
    assert all(c.decode_recovery == 'punctuation_split_after_decode_limit' for c in result.chunks)
    assert len(calls) == 4
    assert all(options == calls[0][1] for _, options in calls)
    assert calls[0][1] == {'beam_size': 2, 'max_input_length': 0,
                          'max_decoding_length': 256, 'return_end_token': True}


def test_normal_translation_and_intentional_repetition_do_not_trigger_recovery():
    source = 'Please repeat, repeat, repeat the experiment.'
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        return native(['请重复重复重复实验。', '</s>'])

    result = provider(decode).translate(source)
    assert len(calls) == 1 and len(result.chunks) == 1
    assert result.chunks[0].decode_recovery is None
    assert 'decode_recovery' not in result.model_dump_json()
    assert result.translated_text == '请重复重复重复实验。'


@pytest.mark.parametrize('source', ['No punctuation anywhere', 'a, ' * 8 + 'last'])
def test_recovery_budget_and_no_boundary_fail_without_unbounded_retries(source):
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        return native(['incomplete'])

    with pytest.raises(TranslationFailed):
        provider(decode).translate(source)
    assert len(calls) == 1


def test_a_failed_child_decode_does_not_recurse_or_return_partial_success():
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        return native(['still incomplete'])

    with pytest.raises(TranslationFailed):
        provider(decode).translate('First clause, second clause. Next sentence.')
    assert len(calls) == 2


def test_unrelated_native_failure_does_not_trigger_recovery():
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        raise RuntimeError('native failed')

    with pytest.raises(RuntimeError):
        provider(decode).translate('First. Second.')
    assert len(calls) == 1


def test_recovery_preserves_decimal_and_grouped_amounts_and_validates_marker():
    source = 'Amount is $2,000.50,\t then -2.5 units;\n next test.'
    assert recovery_parts(source) == ['Amount is $2,000.50,\t ', 'then -2.5 units;\n ', 'next test.']
    assert ''.join(recovery_parts(source)) == source
    with pytest.raises(ValidationError):
        TranslationChunk(source_text='original', translated_text='译文', decode_recovery='fake')


def test_recovery_reserves_capacity_for_all_original_parts(monkeypatch):
    from lecture_copilot.translation import provider as module

    parts = ['first, last'] * 64
    monkeypatch.setattr(module, 'split_source', lambda text, encode: parts)
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        return native(['incomplete'])

    with pytest.raises(TranslationFailed):
        provider(decode).translate(''.join(parts))
    assert len(calls) == 1


def test_split_child_token_budget_is_checked_before_native_retry():
    calls = []

    def decode(inputs, **options):
        calls.append(inputs)
        return native(['incomplete'])

    model = provider(decode)
    text = 'First clause, second clause.'
    model.source.encode = lambda part, out_type: [part] if part == text else ['x'] * 181
    with pytest.raises(TranslationFailed):
        model.translate(text)
    assert len(calls) == 1

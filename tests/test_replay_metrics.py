import pytest
from test_classroom_benchmark import ASR, Clock, Translator, audio

from lecture_copilot.classroom_benchmark import run
from lecture_copilot.replay_metrics import distribution, summarize


@pytest.mark.parametrize('paced', [False, True])
def test_full_buffer_wait_is_distinct_from_processing_and_refresh_gap(paced):
    clock = Clock()
    with audio(30) as source:
        report = run(source, ASR(clock), Translator(clock), paced=paced,
                     clock=clock.clock, wait=clock.wait)
    stats = summarize(report)
    assert stats['asr_service']['p95_seconds'] == 8
    assert stats['translation_service']['p95_seconds'] == 2
    assert stats['simulated_last_sample_to_translation']['p95_seconds'] == 10
    assert stats['simulated_first_sample_to_translation']['p95_seconds'] == 25
    assert stats['simulated_translation_refresh_gap']['max_seconds'] == 15
    assert stats['observed_first_sample_to_translation'] == (distribution([25, 25]) if paced else None)
    assert not stats['browser_network_latency_measured']
    assert 'PRIVATE' not in str(stats)


def test_empty_and_failed_chunks_cannot_masquerade_as_fast_translations():
    clock = Clock()
    with audio(15) as source:
        report = run(source, ASR(clock, text=''), Translator(clock), clock=clock.clock)
    stats = summarize(report)
    assert stats['empty_speech_chunks'] == 1 and stats['translated_chunks'] == 0
    assert stats['translation_service']['count'] == 0
    assert stats['simulated_first_sample_to_translation']['p95_seconds'] is None
    with audio(15) as source:
        failed = run(source, ASR(clock), Translator(clock, mismatch=True), clock=clock.clock)
    assert summarize(failed)['translated_chunks'] == 0


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -1, True, '1'])
def test_invalid_latencies_rejected(value):
    with pytest.raises(ValueError):
        distribution([value])


def test_quantiles_and_failed_asr_exclusion():
    assert distribution(list(range(1, 21))) == {
        'count': 20, 'p50_seconds': 10, 'p95_seconds': 19, 'max_seconds': 20}
    clock = Clock()
    with audio(15) as source:
        report = run(source, ASR(clock, error=RuntimeError()), Translator(clock), clock=clock.clock)
    assert summarize(report)['asr_service']['count'] == 0

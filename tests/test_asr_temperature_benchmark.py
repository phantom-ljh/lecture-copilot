import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_classroom_benchmark import Clock, audio

spec = importlib.util.spec_from_file_location('temperature_benchmark',
    Path(__file__).resolve().parents[1] / 'tools/benchmark_asr_temperature.py')
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


def setup(clock, fail=None):
    class Service:
        def __init__(self, policy):
            self.policy, self.calls = policy, []

        def transcribe(self, filename, content, language):
            self.calls.append(filename)
            clock.now += 3 if self.policy == 'default_fallback' else 2
            if fail == (self.policy, filename):
                raise RuntimeError('PRIVATE_TEXT')
            return SimpleNamespace(raw_text='one wrong' if self.policy == 'default_fallback'
                else 'one two', decode_timing=None)

    services = {policy: Service(policy) for policy in benchmark.POLICIES}
    reference = SimpleNamespace(items=[{'sample_count': 240000}] * 2,
        references=[['one', 'two']] * 2, source={'source_id': 'fixture'})
    return services, reference


def test_equal_coverage_paired_scoring_excludes_warmup_and_exports_no_text():
    clock = Clock()
    services, reference = setup(clock)
    with audio(30) as source:
        report = benchmark.run(source, reference, [0, 1], services, clock=clock.clock)
    assert report['summary']['paired_completed'] == 2
    results = report['summary']['policies']
    assert results['default_fallback']['total_seconds'] == 6
    assert results['temperature_zero']['total_seconds'] == 4
    assert results['default_fallback']['segmented_word_error_rate'] == .5
    assert results['temperature_zero']['segmented_word_error_rate'] == 0
    assert all(service.calls == ['warmup.wav', 'paired.wav', 'paired.wav'] for service in services.values())
    assert not report['production_policy_changed'] and not report['human_accuracy_verified']
    assert all('transcript_sha256' in item[policy] and 'raw_text' not in item[policy]
               for item in report['items'] for policy in benchmark.POLICIES)


def test_failure_is_retained_and_not_given_a_better_score_by_reduced_coverage():
    clock = Clock()
    services, reference = setup(clock, ('temperature_zero', 'paired.wav'))
    with audio(30) as source:
        report = benchmark.run(source, reference, [0], services, clock=clock.clock)
    assert report['status'] == 'failed'
    assert report['items'][0]['temperature_zero']['status'] == 'failed'
    assert report['summary']['paired_completed'] == 0 and report['summary']['excluded'] == 1
    assert report['summary']['policies']['temperature_zero']['segmented_word_error_rate'] is None
    assert 'PRIVATE_TEXT' not in str(report)


def test_budget_exhaustion_retains_unpaired_attempt():
    clock = Clock()
    services, reference = setup(clock)
    with audio(30) as source:
        report = benchmark.run(source, reference, [0, 1], services, clock=clock.clock, budget=6)
    assert report['status'] == 'budget_exhausted'
    assert report['summary']['paired_completed'] == 0
    assert report['summary']['excluded'] == 1
    assert report['items'][0]['temperature_zero']['status'] == 'not_attempted'


@pytest.mark.parametrize('sequences', [[], [0, 0], [-1], [2], [True]])
def test_invalid_selection_rejected_before_inference(sequences):
    clock = Clock()
    services, reference = setup(clock)
    with audio(30) as source, pytest.raises(ValueError):
        benchmark.run(source, reference, sequences, services)
    assert all(not service.calls for service in services.values())


def test_candidate_uses_the_same_provider_option_as_live_preview(monkeypatch):
    calls = []
    monkeypatch.setattr(benchmark.FasterWhisperProvider, '__init__',
                        lambda self, path, **options: calls.append((path, options)))
    benchmark.TemperatureZeroProvider(Path('model'))
    assert calls == [(Path('model'), {'temperature_zero': True})]


def test_generic_paired_probe_preserves_distinct_beam_labels():
    clock = Clock()
    original, reference = setup(clock)
    services = dict(zip(('beam5', 'beam3'), original.values()))
    with audio(30) as source:
        report = benchmark.run(source, reference, [0, 1], services, clock=clock.clock,
            policies=('beam5', 'beam3'), scope='selected_beam_width_comparison', note='beam probe')
    assert report['scope'] == 'selected_beam_width_comparison' and report['note'] == 'beam probe'
    assert set(report['summary']['policies']) == {'beam5', 'beam3'}
    assert report['summary']['paired_completed'] == 2
    assert report['summary']['policies']['beam3']['counts']['reference_units'] == 4


@pytest.mark.parametrize('policies', [(), ('one',), ('one', 'one'), ['one', 'two']])
def test_invalid_policy_pairs_rejected_before_inference(policies):
    clock = Clock()
    services, reference = setup(clock)
    with audio(30) as source, pytest.raises(ValueError):
        benchmark.run(source, reference, [0], services, clock=clock.clock, policies=policies)
    assert all(not service.calls for service in services.values())

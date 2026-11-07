import io
import json
import wave

import pytest

from lecture_copilot import asr_alignment_benchmark as benchmark
from lecture_copilot.asr.audio import ASRTimeout, inspect_audio
from lecture_copilot.asr.caption_corpus import Cue
from lecture_copilot.asr.models import ASRDecodeTiming, TranscriptionResult
from lecture_copilot.classroom_benchmark import wav_chunk
from lecture_copilot.classroom_caption_reference import CaptionReference


class Clock:
    now = 0

    def __call__(self):
        return self.now


class Service:
    def __init__(self, policy, clock, fail=False):
        self.policy, self.clock, self.fail = policy, clock, fail
        self.calls = []
        self.closed = False

    def transcribe(self, filename, data, language):
        self.calls.append((filename, data, language))
        self.clock.now += 2
        if self.fail and len(self.calls) == 2:
            raise ASRTimeout('private audio diagnostics')
        source, _ = inspect_audio(filename, data)
        with wave.open(io.BytesIO(data)) as audio:
            seconds = audio.getnframes() / 16000
        text = 'private reference' if self.policy == benchmark.POLICIES[1] else 'private'
        return TranscriptionResult(source=source, engine='fixture', model_name='fixture',
            language=language, duration_seconds=seconds, inference_seconds=1,
            raw_text=text, segments=[{'start_seconds': 0, 'end_seconds': 1, 'text': text}],
            decode_timing=ASRDecodeTiming(first_pass_seconds=1,
                first_pass_word_alignment=self.policy == benchmark.POLICIES[1]))

    def close(self):
        self.closed = True


def inputs():
    clock = Clock()
    services = {p: Service(p, clock) for p in benchmark.POLICIES}
    audio = wave.open(io.BytesIO(wav_chunk(b'\0\0' * (45 * 16000))))  # noqa: SIM115 - caller closes handle
    reference = CaptionReference([Cue(i, i + 15, 'private reference')
        for i in range(0, 45, 15)], 45 * 16000, 15)
    return clock, services, audio, reference


def test_pairing_warmups_alternate_order_and_export_no_transcript():
    clock, services, audio, reference = inputs()
    with audio:
        report = benchmark.run(audio, reference, [0, 1, 2], services, clock=clock)
    assert report['status'] == 'completed'
    assert report['warmup_calls'] == 2
    assert report['items'][1]['execution_order'] == list(benchmark.POLICIES[::-1])
    assert all(len(s.calls) == 4 for s in services.values())
    assert services['retry'].calls == services['short_first_alignment'].calls
    assert report['comparison']['paired_completed_windows'] == 3
    assert report['comparison']['policies']['retry']['segmented_word_error_rate'] == .5
    assert report['comparison']['policies']['short_first_alignment']['segmented_word_error_rate'] == 0
    assert not report['comparison']['promotion_approved']
    assert all(i['hypothesis_changed'] for i in report['items'])
    assert 'private' not in json.dumps(report)


def test_timeout_is_excluded_from_both_quality_denominators():
    clock, services, audio, reference = inputs()
    services['short_first_alignment'].fail = True
    with audio:
        report = benchmark.run(audio, reference, [0, 1], services, clock=clock)
    assert report['status'] == 'partial'
    assert report['items'][0]['short_first_alignment']['status'] == 'timeout'
    assert report['items'][0]['hypothesis_changed'] is None
    assert report['comparison']['paired_completed_windows'] == 1
    assert report['comparison']['excluded_windows'] == 1
    assert report['comparison']['policies']['retry']['counts']['reference_units'] == 2
    assert 'private' not in json.dumps(report)


def test_budget_exhaustion_during_warmup_is_not_success():
    clock, services, audio, reference = inputs()
    with audio:
        report = benchmark.run(audio, reference, [0], services, clock=clock, budget_seconds=1)
    assert report['status'] == 'budget_exhausted'
    assert report['warmup_calls'] == 1 and report['items'] == []
    assert report['comparison']['paired_completed_windows'] == 0


@pytest.mark.parametrize('value', ['', '0,0', '-1', '3', ',1', 'x', ','.join(map(str, range(17)))])
def test_invalid_selection_is_rejected(value):
    with pytest.raises(ValueError):
        benchmark.selection(value, 3)


def test_cli_exclusive_output_and_cleanup(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path
    clock = Clock()
    owned = []

    def factory(policy, *args):
        service = Service(policy, clock)
        owned.append(service)
        return service

    monkeypatch.setattr(benchmark, 'factory', factory)
    data = b'WEBVTT\n\n00:00:00.000 --> 00:00:30.000\nprivate reference\n'
    source = json.loads(Path('benchmarks/public-caption-sources/mit-804-lecture1.json').read_text())
    source['captions_sha256'] = hashlib.sha256(data).hexdigest()
    captions, manifest, audio, output = [tmp_path / p for p in ('caption.vtt', 'source.json', 'audio.wav', 'out.json')]
    captions.write_bytes(data)
    manifest.write_text(json.dumps(source))
    audio.write_bytes(wav_chunk(b'\0\0' * 480000))
    args = ['--captions', str(captions), '--caption-source', str(manifest), '--audio', str(audio),
        '--model', str(tmp_path), '--output', str(output), '--sequences', '0,1']
    assert benchmark.main(args) == 0
    report = json.loads(output.read_text())
    assert report['cleanup_completed'] and all(s.closed for s in owned)
    assert 'private' not in json.dumps(report)
    original = output.read_bytes()
    assert benchmark.main(args) == 2
    assert output.read_bytes() == original and len(owned) == 2


def test_unbound_source_fails_before_scoring():
    clock, services, audio, reference = inputs()
    original = services['retry'].transcribe

    def mismatch(*args):
        result = original(*args)
        result.source.sha256 = 'a' * 64
        return result

    services['retry'].transcribe = mismatch
    with audio:
        report = benchmark.run(audio, reference, [0], services, clock=clock)
    assert report['status'] == 'failed' and report['items'] == []
    assert report['comparison']['paired_completed_windows'] == 0


def test_wrong_policy_metadata_is_not_a_completed_pair():
    clock, services, audio, reference = inputs()
    original = services['short_first_alignment'].transcribe

    def mismatch(*args):
        result = original(*args)
        result.decode_timing.first_pass_word_alignment = False
        return result

    services['short_first_alignment'].transcribe = mismatch
    with audio:
        report = benchmark.run(audio, reference, [0], services, clock=clock)
    assert report['status'] == 'partial'
    assert report['comparison']['paired_completed_windows'] == 0


def test_interrupt_remains_visible_without_private_diagnostics():
    clock, services, audio, reference = inputs()
    original = services['retry'].transcribe

    def interrupt(*args):
        if len(services['retry'].calls) == 1:
            raise KeyboardInterrupt
        return original(*args)

    services['retry'].transcribe = interrupt
    with audio:
        report = benchmark.run(audio, reference, [0], services, clock=clock)
    assert report['status'] == 'interrupted'
    assert report['items'][0]['retry']['status'] == 'interrupted'
    assert 'private' not in json.dumps(report)

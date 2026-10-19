"""Native benchmark reporting tests use explicitly synthetic model substitutes."""
import hashlib
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_online_core import FakeDecoder, FakeEngine

from lecture_copilot.asr.online import OnlineSessions, OnlineUnavailable
from tools import benchmark_online_asr as benchmark


class FakeService:
    engine_type = FakeEngine
    def __init__(self, *_): self.manager = OnlineSessions(self.engine_type())
    def accept(self, packet): return self.manager.accept(packet)
    def __enter__(self): return self
    def __exit__(self, *_): self.manager.close()


class QuietDecoder(FakeDecoder):
    def step(self, pcm): super().step(pcm); return '', True
    def finish(self): return '', 0


class QuietEngine(FakeEngine):
    def create(self): return QuietDecoder(self)


class QuietService(FakeService): engine_type = QuietEngine


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.audio, self.output = root / 'private-audio.wav', root / 'report.json'
        with wave.open(str(self.audio), 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000)
            audio.writeframes(b'\0\0' * 240000)
        self.argv = ['benchmark', '--audio', str(self.audio), '--manifest', 'unavailable.json',
            '--manifest-sha256', 'a' * 64, '--seconds', '15', '--packet-ms', '1000',
            '--accelerated', '--output', str(self.output)]
        self.model = SimpleNamespace(model_id='synthetic', revision='a' * 40, license_id='Apache-2.0')

    def tearDown(self): self.temp.cleanup()

    def test_existing_report_is_preserved_before_any_model_work(self):
        self.output.write_text('KEEP')
        with patch.object(sys, 'argv', self.argv), patch.object(benchmark, 'OnlineProcess') as service:
            with self.assertRaises(ValueError): benchmark.main()
            service.assert_not_called()
        self.assertEqual(self.output.read_text(), 'KEEP')

    def test_model_unavailability_saves_safe_failure_and_returns_nonzero(self):
        with patch.object(sys, 'argv', self.argv), patch.object(benchmark, 'load_model_manifest',
                side_effect=OnlineUnavailable('PRIVATE')):
            self.assertEqual(benchmark.main(), 1)
        receipt = self.output.read_text()
        self.assertNotIn('PRIVATE', receipt)
        self.assertNotIn('private-audio.wav', receipt)
        result = json.loads(receipt)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['native_inference_completed'])

    def test_accelerated_trace_binds_source_and_does_not_export_spoken_text(self):
        with patch.object(sys, 'argv', self.argv), patch.object(benchmark, 'load_model_manifest',
                return_value=self.model), patch.object(benchmark, 'OnlineProcess', FakeService):
            self.assertEqual(benchmark.main(), 0)
        result = json.loads(self.output.read_text())
        self.assertEqual(result['accepted_samples'], 240000)
        self.assertEqual(result['input_packet_count'], 15)
        self.assertFalse(result['wall_clock_paced'])
        self.assertFalse(result['publisher_caption_scoring_completed'])
        self.assertEqual(result['audio_sha256'], hashlib.sha256(self.audio.read_bytes()).hexdigest())
        self.assertTrue(result['cleanup_completed'])
        self.assertNotIn('final:240000', self.output.read_text())

    def test_empty_endpoints_are_not_reported_as_nonempty_speech(self):
        with patch.object(sys, 'argv', self.argv), patch.object(benchmark, 'load_model_manifest',
                return_value=self.model), patch.object(benchmark, 'OnlineProcess', QuietService):
            self.assertEqual(benchmark.main(), 0)
        result = json.loads(self.output.read_text())
        self.assertIsNone(result['first_nonempty_update_seconds'])
        self.assertEqual(result['nonempty_update_gap_seconds']['count'], 0)


if __name__ == '__main__': unittest.main()

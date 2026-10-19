"""Integration checks skip explicitly when the web dependency set is unavailable."""
import unittest
from unittest.mock import patch
from uuid import uuid4

from test_online_core import FakeEngine

from lecture_copilot.asr.online import (
    OnlineBusy,
    OnlineConflict,
    OnlineFailed,
    OnlineSessions,
    OnlineTimeout,
    OnlineUnavailable,
)

try:
    from fastapi.testclient import TestClient

    from lecture_copilot.config import Settings
    from lecture_copilot.main import app
    WEB_AVAILABLE = True
except ImportError:
    WEB_AVAILABLE = False


@unittest.skipUnless(WEB_AVAILABLE, 'complete FastAPI/httpx/pydantic-settings environment unavailable')
class OnlineHTTPTests(unittest.TestCase):
    def setUp(self):
        self.service = OnlineSessions(FakeEngine())
        self.state = patch.object(app.state, 'online_asr_service', self.service, create=True)
        self.state.start()
        self.capacity = patch('lecture_copilot.api.online_asr.require_preview_capacity')
        self.capacity.start()
        self.client = TestClient(app)
        self.params = {'session': str(uuid4()), 'sequence': 0, 'start_sample': 0}
        self.headers = {'Content-Type': 'audio/pcm', 'X-Audio-Format': 's16le-16000-mono'}

    def tearDown(self):
        self.client.close(); self.service.close(); self.capacity.stop(); self.state.stop()

    def send(self, data=b'\0\0' * 1600, **params):
        return self.client.post('/api/v1/audio/online', params={**self.params, **params},
                                content=data, headers=self.headers)

    def test_roundtrip_prefix_binding_and_exact_retry_without_capture_writes(self):
        first = self.send()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()['scope'], 'experimental-online-asr-v1')
        self.assertFalse(first.json()['stable'])
        self.assertTrue(self.send().json()['replayed'])
        self.assertEqual(self.send(sequence=1, start_sample=1600).status_code, 409)
        second = self.send(sequence=1, start_sample=1600,
            previous_chain_sha256=first.json()['source_chain_sha256'])
        self.assertEqual(second.json()['partial_text'], '3200')
        self.assertIn('no-store', second.headers.get('cache-control', ''))

    def test_disabled_configuration_has_no_worker_or_fallback(self):
        app.state.online_asr_service = None
        self.assertEqual(self.send().status_code, 503)

    def test_encoding_and_packet_limits_are_rejected_before_model_work(self):
        self.assertEqual(self.send(b'\0\0' * 16001).status_code, 413)
        self.assertEqual(self.send(b'\0').status_code, 422)
        self.assertEqual(self.send(b'\0\0' * 1599).status_code, 422)
        self.headers['X-Audio-Format'] = 'float32'
        self.assertEqual(self.send().status_code, 415)
        self.assertFalse(self.service.streams)

    def test_formal_priority_rejects_before_decoder_state_changes(self):
        from lecture_copilot.capture.preview import PreviewBusy
        with patch('lecture_copilot.api.online_asr.require_preview_capacity', side_effect=PreviewBusy):
            result = self.send()
        self.assertEqual(result.status_code, 429)
        self.assertEqual(result.headers['Retry-After'], '1')
        self.assertFalse(self.service.streams)

    def test_failure_statuses_do_not_leak_native_diagnostics(self):
        for error, status in [(OnlineBusy, 429), (OnlineConflict, 409), (OnlineTimeout, 504),
                (OnlineUnavailable, 503), (OnlineFailed, 502)]:
            with self.subTest(error=error), patch.object(self.service, 'accept', side_effect=error('PRIVATE')):
                response = self.send()
                self.assertEqual(response.status_code, status)
                self.assertNotIn('PRIVATE', response.text)

    def test_configuration_requires_both_model_path_and_hash(self):
        self.assertIsNone(Settings(_env_file=None).online_asr_manifest_path)
        for values in [{'online_asr_manifest_path': 'model.json'}, {'online_asr_manifest_sha256': 'a' * 64}]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                Settings(_env_file=None, **values)
        configured = Settings(_env_file=None, online_asr_manifest_path='model.json',
                              online_asr_manifest_sha256='a' * 64)
        self.assertEqual(configured.online_asr_manifest_sha256, 'a' * 64)

    def test_lifespan_closes_online_worker_and_clears_its_reference(self):
        from lecture_copilot.config import settings
        with patch.object(settings, 'online_asr_manifest_path', 'manifest.json'), \
                patch.object(settings, 'online_asr_manifest_sha256', 'a' * 64), \
                patch('lecture_copilot.main.OnlineProcess') as factory:
            with TestClient(app):
                self.assertIs(app.state.online_asr_service, factory.return_value)
            factory.return_value.close.assert_called_once()
            self.assertIsNone(app.state.online_asr_service)


if __name__ == '__main__': unittest.main()

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lecture_copilot.asr.online import RATE, OnlineUnavailable
from lecture_copilot.asr.online_model import ROLES, load_model_manifest
from lecture_copilot.asr.sherpa_online import TAIL_SAMPLES, SherpaDecoder, SherpaOnlineEngine


def fixture_model(root):
    files = {}
    for role in ROLES:
        name = role + ('.onnx' if role in ('encoder', 'decoder', 'joiner') else '.txt')
        data = (role + ' synthetic fixture').encode()
        (root / name).write_bytes(data)
        files[role] = {'name': name, 'sha256': hashlib.sha256(data).hexdigest()}
    return {'schema_version': 'online-transducer-v1', 'model_id': 'synthetic/fixture',
            'revision': 'a' * 40, 'license_id': 'Apache-2.0', 'language': 'en',
            'source_url': 'https://huggingface.co/synthetic/fixture/tree/' + 'a' * 40,
            'files': files}


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.manifest = fixture_model(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def save(self):
        path = self.root / 'manifest.json'
        data = json.dumps(self.manifest).encode()
        path.write_bytes(data)
        return path, hashlib.sha256(data).hexdigest()

    def test_verifies_every_local_role_and_manifest_before_native_import(self):
        path, sha = self.save()
        result = load_model_manifest(path, sha)
        self.assertEqual(result.sha256, sha)
        self.assertEqual(set(result.files), set(ROLES))

    def test_changed_manifest_is_not_trusted_even_with_valid_file_hashes(self):
        path, sha = self.save()
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaises(OnlineUnavailable):
            load_model_manifest(path, sha)

    def test_tampered_missing_empty_and_symlink_assets_are_rejected(self):
        for damage in ['tamper', 'missing', 'empty', 'symlink']:
            with self.subTest(damage=damage):
                self.manifest = fixture_model(self.root)
                path, sha = self.save()
                asset = self.root / self.manifest['files']['encoder']['name']
                if damage == 'tamper': asset.write_bytes(b'changed')
                if damage == 'empty': asset.write_bytes(b'')
                if damage == 'missing': asset.unlink()
                if damage == 'symlink':
                    asset.unlink(); asset.symlink_to(self.root / 'decoder.onnx')
                with self.assertRaises(OnlineUnavailable):
                    load_model_manifest(path, sha)
                if asset.is_symlink(): asset.unlink()

    def test_rejects_unpinned_sources_nonreviewed_licenses_and_other_languages(self):
        baseline = fixture_model(self.root)
        for key, value in [('license_id', 'unknown'), ('language', 'auto'), ('revision', 'main'),
                ('source_url', 'https://huggingface.co/model/tree/main'),
                ('source_url', 'https://user:secret@huggingface.co/tree/' + 'a' * 40),
                ('source_url', 'https://huggingface.co/tree/' + 'a' * 40 + '?token=secret')]:
            self.manifest = {**baseline, key: value}
            with self.subTest(key=key), self.assertRaises(OnlineUnavailable):
                load_model_manifest(*self.save())

    def test_rejects_traversal_duplicate_roles_and_extra_fields(self):
        for name in ['../model.onnx', '/model.onnx', '..', '.', 'http://example']:
            self.manifest = fixture_model(self.root)
            self.manifest['files']['encoder']['name'] = name
            with self.subTest(name=name), self.assertRaises(OnlineUnavailable):
                load_model_manifest(*self.save())
        self.manifest = fixture_model(self.root)
        self.manifest['files']['encoder'] = self.manifest['files']['decoder']
        with self.assertRaises(OnlineUnavailable): load_model_manifest(*self.save())
        self.manifest = fixture_model(self.root); self.manifest['trust_remote_code'] = True
        with self.assertRaises(OnlineUnavailable): load_model_manifest(*self.save())

    def test_factory_uses_reviewed_cpu_api_and_no_automatic_asset_resolution(self):
        captured = {}
        def create(**kwargs):
            captured.update(kwargs)
            return 'recognizer'
        module = SimpleNamespace(__version__='1.13.8', OnlineRecognizer=SimpleNamespace(from_transducer=create))
        with patch.dict('sys.modules', {'sherpa_onnx': module}):
            engine = SherpaOnlineEngine(*self.save())
        self.assertEqual(engine.recognizer, 'recognizer')
        self.assertEqual(captured['provider'], 'cpu')
        self.assertEqual(captured['num_threads'], 2)
        self.assertEqual(captured['decoding_method'], 'greedy_search')
        self.assertTrue(captured['enable_endpoint_detection'])
        self.assertTrue(all(Path(captured[k]).is_file() for k in ('encoder', 'decoder', 'joiner', 'tokens')))

    def test_runtime_version_drift_fails_without_fallback_or_model_download(self):
        module = SimpleNamespace(__version__='unreviewed')
        with patch.dict('sys.modules', {'sherpa_onnx': module}), self.assertRaises(OnlineUnavailable):
            SherpaOnlineEngine(*self.save())


class DecoderTests(unittest.TestCase):
    def test_frame_normalization_state_continuity_and_explicit_flush_padding(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest('NumPy is required for the native adapter contract test')
        class NativeStream:
            def __init__(self): self.frames = []; self.finished = False
            def accept_waveform(self, rate, values):
                self.frames.append(values.copy()); self.rate = rate
            def input_finished(self): self.finished = True
        class Recognizer:
            def create_stream(self): return NativeStream()
            def is_ready(self, stream): return False
            def get_result(self, stream): return 'raw native hypothesis'
            def is_endpoint(self, stream): return False
        decoder = SherpaDecoder(Recognizer())
        stream = decoder.stream
        pcm = np.array([-32768, 0, 32767], dtype='<i2').tobytes()
        self.assertEqual(decoder.step(pcm), ('raw native hypothesis', False))
        decoder.step(pcm)
        self.assertIs(decoder.stream, stream)
        self.assertEqual(stream.rate, RATE)
        np.testing.assert_array_equal(stream.frames[0], np.array([-1, 0, 32767/32768], dtype=np.float32))
        _text, padding = decoder.finish()
        self.assertEqual(padding, TAIL_SAMPLES)
        self.assertEqual(len(stream.frames[-1]), TAIL_SAMPLES)
        self.assertTrue(stream.finished)
        self.assertTrue(np.all(stream.frames[-1] == 0))
        decoder.close(); self.assertIsNone(decoder.stream)

    def test_nonprogressing_native_decoder_is_bounded(self):
        class Recognizer:
            def create_stream(self): return object()
            def is_ready(self, _): return True
            def decode_stream(self, _): pass
        decoder = SherpaDecoder(Recognizer())
        with self.assertRaises(ValueError): decoder._drain()


if __name__ == '__main__':
    unittest.main()

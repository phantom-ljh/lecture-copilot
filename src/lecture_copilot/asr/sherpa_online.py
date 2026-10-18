"""Optional CPU streaming backend via the public sherpa-onnx 1.13.8 API.

API/lifecycle references and Apache-2.0 notices: docs/open_source_asr_20261018.md.
No upstream implementation is vendored and no runtime model acquisition occurs.
"""
from lecture_copilot.asr.online import OnlineUnavailable, RATE
from lecture_copilot.asr.online_model import load_model_manifest

MAX_DECODE_STEPS = 512
TAIL_SAMPLES = 10560  # 0.66s decoder-only flush padding, reported separately.


class SherpaOnlineEngine:
    def __init__(self, manifest_path, expected_sha256):
        self.model = load_model_manifest(manifest_path, expected_sha256)
        self.manifest_sha256 = self.model.sha256
        try:
            import sherpa_onnx
            if sherpa_onnx.__version__ != '1.13.8':
                raise ValueError('reviewed sherpa-onnx runtime version required')
            self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                encoder=str(self.model.files['encoder']), decoder=str(self.model.files['decoder']),
                joiner=str(self.model.files['joiner']), tokens=str(self.model.files['tokens']),
                num_threads=2, sample_rate=RATE, feature_dim=80, provider='cpu',
                decoding_method='greedy_search', enable_endpoint_detection=True,
                rule1_min_trailing_silence=2.4, rule2_min_trailing_silence=1.2,
                rule3_min_utterance_length=20)
        except (ImportError, OSError, RuntimeError, ValueError, TypeError, AttributeError) as error:
            raise OnlineUnavailable('install the pinned server online ASR extra and compatible assets') from error

    def create(self):
        return SherpaDecoder(self.recognizer)


class SherpaDecoder:
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self.stream = recognizer.create_stream()

    def _drain(self):
        steps = 0
        while self.recognizer.is_ready(self.stream):
            if steps >= MAX_DECODE_STEPS:
                raise ValueError('native online decode progress budget exceeded')
            self.recognizer.decode_stream(self.stream)
            steps += 1
        return self.recognizer.get_result(self.stream)

    def step(self, pcm):
        import numpy as np
        samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
        self.stream.accept_waveform(RATE, samples)
        text = self._drain()
        return text, bool(self.recognizer.is_endpoint(self.stream))

    def finish(self):
        import numpy as np
        # Never label the tail as captured input or include it in source hashes.
        self.stream.accept_waveform(RATE, np.zeros(TAIL_SAMPLES, dtype=np.float32))
        self.stream.input_finished()
        return self._drain(), TAIL_SAMPLES

    def close(self):
        # Release feature/encoder/decoder caches on every endpoint or failure.
        self.stream = None

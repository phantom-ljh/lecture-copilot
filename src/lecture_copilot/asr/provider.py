import hashlib
import os
import sys
import time
import wave
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

from lecture_copilot.asr.audio import ASRUnavailable, AudioError
from lecture_copilot.asr.encoder_reuse import (
    RetryEncoderMixin,
    begin_alignment_retry,
    encoder_scope,
)
from lecture_copilot.asr.hint_policy import validate_hint_profile
from lecture_copilot.asr.models import (
    ASRDecodeTiming,
    ASRDecodingHints,
    AudioSource,
    TimestampRecovery,
    TranscriptionResult,
    TranscriptSegment,
    TranscriptWord,
)

MODEL_FILES = ("model.bin", "config.json", "tokenizer.json")


class ASRProvider(Protocol):
    def transcribe(
        self, audio: Path, source: AudioSource, duration: float, language: str,
        *, decoding_hints: ASRDecodingHints | None = None,
    ) -> TranscriptionResult: ...


class FasterWhisperProvider:
    engine = "faster-whisper"

    @property
    def engine_version(self):
        return version("faster-whisper")

    def __init__(self, model_path: Path, *, short_first_alignment: bool = False,
                 include_words: bool = False, temperature_zero: bool = False,
                 beam_size: int = 5, cpu_threads: int = 2,
                 preview_alignment_first: bool = False, reuse_retry_encoder: bool = True,
                 short_text_decode: bool = False, short_vad_policy: str = 'native'):
        if short_vad_policy not in ('native', 'retain_quiet'):
            raise ValueError('unsupported short VAD policy')
        if short_vad_policy != 'native' and short_text_decode is not True:
            raise ValueError('short VAD exploration requires text decoding')
        self.short_vad_policy = short_vad_policy
        if type(short_text_decode) is not bool:
            raise ValueError("short_text_decode must be an explicit boolean")
        self.short_text_decode = short_text_decode
        if type(reuse_retry_encoder) is not bool:
            raise ValueError("reuse_retry_encoder must be an explicit boolean")
        self.reuse_retry_encoder = reuse_retry_encoder
        if type(short_first_alignment) is not bool:
            raise ValueError("short_first_alignment must be an explicit boolean")
        if type(include_words) is not bool:
            raise ValueError("include_words must be an explicit boolean")
        if type(temperature_zero) is not bool:
            raise ValueError("temperature_zero must be an explicit boolean")
        if type(beam_size) is not int or beam_size not in (1, 3, 5):
            raise ValueError("beam_size must be one of 1, 3 or 5")
        if type(cpu_threads) is not int or cpu_threads not in (2, 4):
            raise ValueError("cpu_threads must be 2 or 4")
        if type(preview_alignment_first) is not bool:
            raise ValueError("preview_alignment_first must be an explicit boolean")
        self.preview_alignment_first = preview_alignment_first
        self.beam_size = beam_size
        self.cpu_threads = cpu_threads
        self.temperature_zero = temperature_zero
        self.include_words = include_words
        self.short_first_alignment = short_first_alignment
        if not model_path.is_dir() or not all(
            (model_path / name).is_file() for name in MODEL_FILES
        ):
            raise ASRUnavailable("configure a complete local CTranslate2 Whisper model directory")
        # ONNX VAD can initialize telemetry during import. The environment opt-out
        # must precede faster-whisper; API-only suppression is too late on Linux.
        os.environ['ORT_DISABLE_TELEMETRY'] = '1'
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise ASRUnavailable("install lecture-copilot[asr]") from exc
        runtime = sys.modules.get('onnxruntime')
        if runtime is not None:
            runtime.disable_telemetry_events()
        self.model_name = model_path.name
        with (model_path / "model.bin").open("rb") as weights:
            self.model_sha256 = hashlib.file_digest(weights, "sha256").hexdigest()
        class ReusingWhisperModel(RetryEncoderMixin, WhisperModel):
            pass

        self.model = ReusingWhisperModel(
            str(model_path.resolve()),
            device="cpu",
            compute_type="int8",
            cpu_threads=cpu_threads,
            num_workers=1,
            local_files_only=True,
        )

    def warmup(self):
        """Initialize acoustic/decoder kernels with synthetic input; retain no text."""
        import numpy as np

        # Silence with VAD enabled would skip the encoder entirely. One bounded
        # token warms the real acoustic path without decoding a fictitious lecture.
        segments, _ = self.model.transcribe(
            np.zeros(48000, dtype=np.float32), language='en', beam_size=1,
            vad_filter=False, condition_on_previous_text=False,
            without_timestamps=True, temperature=(0.0,), max_new_tokens=1,
        )
        for _ in segments:
            pass

    def transcribe(
        self, audio: Path, source: AudioSource, duration: float, language: str,
        *, decoding_hints: ASRDecodingHints | None = None,
        preview_start_sample: int | None = None,
    ) -> TranscriptionResult:
        can_retry = not self._first_alignment(duration, language, preview_start_sample)
        with encoder_scope(self.model, enabled=self.reuse_retry_encoder and duration <= 30
                           and can_retry):
            return self._transcribe(audio, source, duration, language,
                                    decoding_hints=decoding_hints,
                                    preview_start_sample=preview_start_sample)

    def _first_alignment(self, duration, language, preview_start_sample):
        text_only = self.short_text_decode and language == 'en' and duration <= 15
        return self.include_words or (not text_only and (
            (self.short_first_alignment and duration <= 30)
            or (self.preview_alignment_first and preview_start_sample is not None)))

    def _transcribe(
        self, audio: Path, source: AudioSource, duration: float, language: str,
        *, decoding_hints: ASRDecodingHints | None = None,
        preview_start_sample: int | None = None,
    ) -> TranscriptionResult:
        import numpy as np

        if language != "auto" and language not in self.model.supported_languages:
            raise AudioError("selected language is not supported by the configured model")
        if preview_start_sample is not None and (
                type(preview_start_sample) is not int or not 0 < preview_start_sample <= 115200000 - 144000
                or duration != 9 or language != "en" or source.filename != "preview.wav"):
            raise ValueError("invalid rolling preview alignment context")
        options = {}
        if self.short_text_decode and language == 'en' and duration <= 15:
            # Upstream short-form text-token decoding. Native VAD restores source
            # timing; do not invent per-word precision or change longer recordings.
            options['without_timestamps'] = True
            if self.short_vad_policy == 'retain_quiet':
                options['vad_parameters'] = {'threshold': 0.35}
        if self.temperature_zero:
            options['temperature'] = (0.0,)
        if decoding_hints is not None:
            decoding_hints = ASRDecodingHints.model_validate_json(decoding_hints.model_dump_json())
            if language != "en":
                raise AudioError("course decoding hints require explicit English")
            validate_hint_profile(self.model_sha256, self.temperature_zero, duration)
            # Native hotwords are reapplied for each internal decode window, including
            # condition_on_previous_text=False. Reject recipes the native tokenizer
            # would silently truncate, rather than claiming all submitted labels were used.
            tokens = self.model.hf_tokenizer.encode(
                " " + decoding_hints.prompt, add_special_tokens=False,
            ).ids
            if len(tokens) >= self.model.max_length // 2:
                raise AudioError("course hints exceed the local model token budget")
            options["hotwords"] = decoding_hints.prompt

        with wave.open(str(audio), "rb") as handle:
            samples = (
                np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype("float32")
                / 32768
            )
        first_alignment = self._first_alignment(duration, language, preview_start_sample)
        if first_alignment:
            options["word_timestamps"] = True
        started = time.perf_counter()
        segments, info = self.model.transcribe(
            samples,
            language=None if language == "auto" else language,
            beam_size=self.beam_size,
            vad_filter=True,
            condition_on_previous_text=False,
            **options,
        )
        native_segments = list(segments)
        result = [
            TranscriptSegment(start_seconds=item.start, end_seconds=item.end, text=item.text)
            for item in native_segments
        ]
        first_finished = time.perf_counter()
        alignment_seconds = None
        recovery = None
        if not first_alignment and any(item.end_seconds > duration + 1 for item in result):
            # Preserve the rejected native decode before one bounded alignment retry.
            # Do not clamp timestamps or retry malformed/reordered segment output.
            recovery = TimestampRecovery(
                original_segments=result, original_raw_text="".join(item.text for item in result)
            )
            begin_alignment_retry(self.model)
            segments, info = self.model.transcribe(
                samples,
                language=info.language,
                beam_size=self.beam_size,
                vad_filter=True,
                condition_on_previous_text=False,
                word_timestamps=True,
                **options,
            )
            result = [
                TranscriptSegment(start_seconds=item.start, end_seconds=item.end, text=item.text)
                for item in segments
            ]
            alignment_seconds = time.perf_counter() - first_finished
        words = None
        if self.include_words:
            words = []
            for segment in native_segments:
                if segment.words is None:
                    raise ValueError("native alignment words unavailable")
                words.extend(TranscriptWord(start_seconds=w.start, end_seconds=w.end,
                                            text=w.word, probability=w.probability)
                             for w in segment.words)
        return TranscriptionResult(
            source=source,
            engine=self.engine,
            engine_version=self.engine_version,
            model_sha256=self.model_sha256,
            model_name=self.model_name,
            language=info.language,
            duration_seconds=duration,
            inference_seconds=time.perf_counter() - started,
            segments=result,
            raw_text="".join(item.text for item in result),
            words=words,
            timestamp_recovery=recovery,
            decode_timing=ASRDecodeTiming(first_pass_seconds=first_finished - started,
                                        text_token_decode=options.get('without_timestamps', False),
                                        vad_policy=('retain_quiet' if 'vad_parameters' in options else 'native'),
                                        vad_retained_seconds=getattr(info, 'duration_after_vad', None),
                                        alignment_retry_seconds=alignment_seconds,
                                        first_pass_word_alignment=first_alignment),
            decoding_hints=decoding_hints,
        )

"""Ephemeral provisional captions; separate workers, admission and no archive writes."""
import hashlib
import threading
import time
from contextlib import contextmanager
from functools import partial
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.asr.audio import ASRFailed
from lecture_copilot.asr.lane import ASRLane, ASRLaneBusy
from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import (
    serve_aligned_preview_worker,
    serve_alignment_first_preview_worker,
    serve_balanced_preview_worker,
    serve_fast_aligned_preview_worker,
    serve_fast_preview_worker,
    serve_text_preview_worker,
    serve_threaded_preview_worker,
)
from lecture_copilot.capture.preview_audio_buffer import PreviewAudioBuffer, canonical_wav
from lecture_copilot.capture.repository import wav_samples
from lecture_copilot.capture.word_agreement import WordAgreement, WordAgreementTracker
from lecture_copilot.translation.models import TranslationResult, text_hash
from lecture_copilot.translation.quality import review_numbers
from lecture_copilot.translation.warm_service import WarmTranslationService

MAX_PREVIEW_BYTES = 44 + 144000 * 2
MAX_TRANSLATION_CACHE_BYTES = 64 * 1024
TRANSLATION_CACHE_SECONDS = 6
MAX_ASR_CACHE_BYTES = 64 * 1024
ASR_CACHE_SECONDS = 6


class PreviewBusy(Exception):
    pass


class PreviewResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scope: Literal['provisional-caption-v1'] = 'provisional-caption-v1'
    stable: Literal[False] = False
    start_sample: int = Field(ge=0, le=115200000)
    sample_count: int = Field(ge=48000, le=144000)
    transcription: TranscriptionResult
    translation: TranslationResult | None = None
    translation_status: Literal['not_requested', 'empty', 'completed', 'failed']
    agreement: WordAgreement | None = None
    transcription_reused: bool = Field(default=False, strict=True)
    cpu_threads: int = Field(default=2, strict=True, ge=2, le=4)
    beam_size: int = Field(default=5, strict=True, ge=3, le=5)
    decoding_policy: Literal['native_fallback', 'temperature_zero'] = 'native_fallback'

    @model_validator(mode='after')
    def binding(self):
        if self.cpu_threads not in (2, 4):
            raise ValueError("unsupported preview thread count")
        if self.beam_size not in (3, 5):
            raise ValueError("unsupported preview beam width")
        raw = self.transcription
        if (self.sample_count not in (48000, 96000, 144000)
                or self.start_sample + self.sample_count > 115200000
                or raw.source.filename != 'preview.wav'
                or raw.source.size_bytes != 44 + self.sample_count * 2
                or raw.duration_seconds != self.sample_count / 16000
                or raw.language != 'en' or raw.course is not None or raw.decoding_hints is not None
                or raw.corrected_text is not None
                or (self.translation_status == 'completed') != (self.translation is not None)):
            raise ValueError('provisional caption source mismatch')
        if self.agreement is not None:
            a = self.agreement
            if (raw.words is None or a.matched_word_count > len(raw.words)
                    or a.consistent_prefix != ''.join(w.text for w in raw.words[:a.matched_word_count])
                    or a.consistent_prefix + a.pending_text != raw.raw_text):
                raise ValueError('agreement must preserve the aligned raw hypothesis')
        if self.translation is not None and (
                self.translation.source_text != raw.raw_text
                or self.translation.source_sha256 != text_hash(raw.raw_text)):
            raise ValueError('provisional translation source mismatch')
        return self


class PreviewRuntime:
    def __init__(self, config):
        self.agreement_enabled = getattr(config, 'enable_preview_word_agreement', False)
        self.temperature_zero = getattr(config, 'enable_preview_temperature_zero', False)
        self.beam_size = getattr(config, 'preview_beam_size', 5)
        self.cpu_threads = getattr(config, 'preview_cpu_threads', 2)
        if type(self.cpu_threads) is not int or self.cpu_threads not in (2, 4):
            raise ValueError('unsupported preview thread count')
        if type(self.beam_size) is not int or self.beam_size not in (3, 5):
            raise ValueError('unsupported preview beam width')
        worker = (serve_fast_aligned_preview_worker if self.agreement_enabled else serve_fast_preview_worker)
        options = ({'worker_target': worker} if self.temperature_zero else
                   {'worker_target': serve_aligned_preview_worker} if self.agreement_enabled else {})
        if self.beam_size == 3:
            options = {'worker_target': partial(serve_balanced_preview_worker,
                include_words=self.agreement_enabled, temperature_zero=self.temperature_zero)}
        if self.cpu_threads == 4:
            options = {'worker_target': partial(serve_threaded_preview_worker,
                beam_size=self.beam_size, include_words=self.agreement_enabled,
                temperature_zero=self.temperature_zero)}
        self.alignment_first = getattr(config, 'enable_preview_alignment_first', False)
        if self.alignment_first:
            options = {'worker_target': partial(serve_alignment_first_preview_worker,
                beam_size=self.beam_size, cpu_threads=self.cpu_threads,
                include_words=self.agreement_enabled, temperature_zero=self.temperature_zero)}
        self.text_decode = getattr(config, 'enable_preview_text_decode', False)
        if self.text_decode:
            options = {'worker_target': partial(serve_text_preview_worker,
                beam_size=self.beam_size, cpu_threads=self.cpu_threads,
                include_words=self.agreement_enabled, temperature_zero=self.temperature_zero,
                alignment_first=self.alignment_first)}
        model_path = getattr(config, 'preview_asr_model_path', None) or config.asr_model_path
        self.asr = WarmTranscriptionService(model_path, 15, **options)
        self.agreement_tracker = WordAgreementTracker()
        self._agreement_input = None
        self.translator = WarmTranslationService(config.translation_model_path, 10)
        self._slot = threading.BoundedSemaphore(1)
        self._asr_lane = ASRLane() if getattr(config, 'enable_shared_asr_lane', False) else None
        self._asr_lease = None
        self._translation_cache = None
        self._asr_cache = None
        self.audio_buffer = PreviewAudioBuffer()

    @contextmanager
    def admission(self):
        if not self._slot.acquire(blocking=False):
            raise PreviewBusy()
        try:
            lane = getattr(self, '_asr_lane', None)
            if lane is not None:
                try:
                    self._asr_lease = lane.preview()
                except ASRLaneBusy as error:
                    raise PreviewBusy() from error
            yield
        finally:
            self._release_asr_lane()
            self._slot.release()

    def _release_asr_lane(self):
        lease = getattr(self, '_asr_lease', None)
        if lease is not None:
            lease.release()
            self._asr_lease = None

    def formal_asr_admission(self):
        return self._asr_lane.formal()

    def prepare_audio(self, content, start, session, expected_sha, base_sha, delta_start,
                      previous_source=None, previous_text=None):
        self._agreement_input = None
        if (previous_source is None) != (previous_text is None):
            raise ValueError('complete hypothesis acknowledgement required')
        if session is None:
            if any(value is not None for value in (expected_sha, base_sha, delta_start, previous_source, previous_text)):
                raise ValueError('preview session required')
            return content
        if expected_sha is None:
            raise ValueError('complete window checksum required')
        if not hasattr(self, 'audio_buffer'):
            self.audio_buffer = PreviewAudioBuffer()
        complete = self.audio_buffer.prepare(content, start, str(session), expected_sha, base_sha, delta_start)
        self._agreement_input = (str(session), previous_source, previous_text)
        return complete

    def transcribe(self, content, start_sample):
        if getattr(self, '_asr_lane', None) is not None and self._asr_lease is None:
            raise PreviewBusy()
        try:
            return self._transcribe(content, start_sample)
        finally:
            # A slow response consumer or MT work must never hold the heavy-ASR lane.
            self._release_asr_lane()

    def _transcribe(self, content, start_sample):
        count = wav_samples(content)
        if count not in (48000, 96000, 144000) or start_sample + count > 115200000:
            raise ValueError('preview requires three, six or nine seconds')
        recipe = getattr(self, '_agreement_input', None)
        digest = hashlib.sha256(content).hexdigest()
        key = (self.asr, recipe[0], start_sample, digest) if recipe is not None else None
        cached = getattr(self, '_asr_cache', None)
        now = time.monotonic()
        if cached is not None and now - cached[1] >= ASR_CACHE_SECONDS:
            self._asr_cache = cached = None
        reused = cached is not None and key is not None and cached[0] == key
        options = ({'preview_start_sample': start_sample}
                   if getattr(self, 'alignment_first', False) and count == 144000 and start_sample > 0 else {})
        raw = (TranscriptionResult.model_validate_json(cached[2]) if reused else
               self.asr.transcribe('preview.wav', content, 'en', **options))
        # Freeze and fully validate native output before it can enter reusable state.
        if not reused:
            raw = TranscriptionResult.model_validate_json(raw.model_dump_json())
        if raw.source.sha256 != digest:
            raise ValueError('preview checksum mismatch')
        if getattr(self, 'text_decode', False) != bool(
                raw.decode_timing and raw.decode_timing.text_token_decode):
            raise ValueError('preview text decoding policy mismatch')
        if raw.decode_timing and raw.decode_timing.vad_policy != 'native':
            raise ValueError('unselected experimental preview VAD policy')
        agreement = None
        if getattr(self, 'agreement_enabled', False) and recipe is not None:
            if raw.words is None:
                raise ValueError('native aligned words required for agreement')
            agreement = self.agreement_tracker.observe(raw, start_sample, *recipe)
        result = PreviewResult(start_sample=start_sample, sample_count=count,
            transcription=raw, translation_status='not_requested', agreement=agreement,
            transcription_reused=reused,
            beam_size=getattr(self, 'beam_size', 5), cpu_threads=getattr(self, 'cpu_threads', 2),
            decoding_policy='temperature_zero' if getattr(self, 'temperature_zero', False) else 'native_fallback')
        if not reused:
            encoded = raw.model_dump_json()
            self._asr_cache = ((key, time.monotonic(), encoded)
                if key is not None and len(encoded.encode('utf-8')) <= MAX_ASR_CACHE_BYTES else None)
        return result

    def translate(self, initial, requested):
        raw = initial.transcription
        translated = None
        state = 'not_requested'
        cached = getattr(self, '_translation_cache', None)
        now = time.monotonic()
        if cached is not None and now - cached[1] >= TRANSLATION_CACHE_SECONDS:
            self._translation_cache = cached = None
        if requested:
            state = 'empty' if not raw.raw_text.strip() else 'failed'
            if state != 'empty':
                try:
                    translated = (TranslationResult.model_validate_json(cached[2])
                                  if cached is not None and cached[0] == raw.raw_text
                                  else self.translator.translate(raw.raw_text))
                    translated.numeric_review = review_numbers(raw.raw_text, translated.translated_text)
                    state = 'completed'
                except Exception:  # noqa: BLE001 - preview failure must not damage stable captions.
                    translated = None
        result = PreviewResult(start_sample=initial.start_sample, sample_count=initial.sample_count,
            transcription=raw, translation=translated, translation_status=state, agreement=initial.agreement,
            transcription_reused=initial.transcription_reused, decoding_policy=initial.decoding_policy,
            beam_size=initial.beam_size, cpu_threads=initial.cpu_threads)
        if translated is not None and (cached is None or cached[0] != raw.raw_text):
            encoded = translated.model_dump_json()
            self._translation_cache = ((raw.raw_text, time.monotonic(), encoded)
                if len(encoded.encode('utf-8')) + len(raw.raw_text.encode('utf-8')) <= MAX_TRANSLATION_CACHE_BYTES else None)
        return result

    def process(self, content, start_sample, translate):
        return self.translate(self.transcribe(content, start_sample), translate)

    def warmup(self, *, native=False):
        """Preload preview workers using public synthetic input, outside session state."""
        with self.admission():
            if native:
                self.asr.warmup()
            content = canonical_wav(b'\0\0' * 48000)
            raw = self.asr.transcribe('startup-silence.wav', content, 'en')
            if raw.raw_text.strip():
                raise ASRFailed('preview startup silence produced speech')
            self.translator.translate('Hello.')

    def close(self):
        self._translation_cache = None
        self._asr_cache = None
        if hasattr(self, "agreement_tracker"):
            self.agreement_tracker.clear()
        self._agreement_input = None
        if hasattr(self, "audio_buffer"):
            self.audio_buffer.clear()
        try:
            self.translator.close()
        finally:
            self.asr.close()

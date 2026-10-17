"""Request-scoped reuse of an unchanged native encoder result on alignment retry.

Adapted from faster-whisper 1.2.1's generate_segments encoder_output reuse pattern.
Copyright (c) 2023 SYSTRAN. MIT notice: adjacent faster-whisper-MIT.txt.
Native encode/generate/alignment remain upstream implementations; no weights change.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class _State:
    owner: object
    features: object = None
    output: object = None
    retry: bool = False
    hits: int = 0


_current: ContextVar[_State | None] = ContextVar('asr_encoder_retry', default=None)


@contextmanager
def encoder_scope(model, *, enabled):
    state = _State(model) if enabled else None
    token = _current.set(state)
    try:
        yield state
    finally:
        # Drop both acoustic features and native storage even after failure/cancellation.
        if state is not None:
            state.features = state.output = None
        _current.reset(token)


def begin_alignment_retry(model):
    state = _current.get()
    if state is not None and state.owner is model:
        state.retry = True


class RetryEncoderMixin:
    def encode(self, features):
        import numpy as np

        state = _current.get()
        # One standard Whisper window only: at most 1.536 MB of feature storage.
        # Unknown shapes/types bypass reuse, preserving upstream behavior.
        if (state is None or state.owner is not self
                or not isinstance(features, np.ndarray) or features.dtype != np.float32
                or features.ndim != 2 or features.shape[0] not in (80, 128)
                or not 0 < features.shape[1] <= 3000):
            return super().encode(features)
        if (state.retry and state.features is not None
                and state.features.shape == features.shape
                and np.array_equal(state.features, features)):
            state.hits += 1
            return state.output
        snapshot = features.copy()
        output = super().encode(features)
        state.features, state.output = snapshot, output
        return output

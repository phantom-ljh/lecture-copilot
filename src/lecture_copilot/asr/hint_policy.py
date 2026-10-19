"""Keep the measured fast-preview hint regression out of accepted results."""

from lecture_copilot.asr.audio import AudioError
from lecture_copilot.free_models import MODELS

FAST_PREVIEW_WEIGHTS = next(
    model.weight_sha256 for model in MODELS if model.id == "asr-preview-en-base"
)
UNSUPPORTED_HINT_MESSAGE = (
    "Course hints are unavailable for this fast preview model. "
    "Turn off course hints or use the standard transcription model."
)


class ASRHintsUnsupported(AudioError):
    """The selected hint/model combination is outside the supported profile."""


def validate_hint_profile(model_sha256: str, temperature_zero: bool, duration: float):
    # Round 3 accounting WER regressed from 15.5% to 41.5% with title hints.
    # Reject explicitly: dropping a submitted recipe would falsify its provenance.
    # Timestamp mode is not a validated workaround. Other profiles remain experimental.
    if model_sha256 == FAST_PREVIEW_WEIGHTS and temperature_zero and duration <= 15:
        raise ASRHintsUnsupported(UNSUPPORTED_HINT_MESSAGE)

"""One ephemeral preview window, reconstructed from exactly bound PCM deltas."""
import hashlib
import struct
import time
from dataclasses import dataclass

from lecture_copilot.capture.repository import wav_samples

AUDIO_BUFFER_SECONDS = 30
MAX_WINDOW_SAMPLES = 144000


class PreviewBaseMissing(Exception):
    """Caller may resend its complete current window once; never guess a base."""


@dataclass(frozen=True)
class AudioWindow:
    session: str
    start: int
    content: bytes
    sha256: str
    received: float

    @property
    def end(self):
        return self.start + (len(self.content) - 44) // 2


def canonical_wav(pcm):
    return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36 + len(pcm), b'WAVE', b'fmt ',
                       16, 1, 1, 16000, 32000, 2, 16, b'data', len(pcm)) + pcm


class PreviewAudioBuffer:
    def __init__(self):
        self.window = None

    def prepare(self, content, start, session, expected_sha, base_sha=None, delta_start=None):
        """Called under the preview admission slot; no concurrent mutation or disk writes."""
        now = time.monotonic()
        cached = self.window
        if cached is not None and now - cached.received >= AUDIO_BUFFER_SECONDS:
            self.window = cached = None
        count = wav_samples(content)
        if count not in (48000, 96000, MAX_WINDOW_SAMPLES) or start < 0:
            raise ValueError('bounded preview WAV required')
        if (base_sha is None) != (delta_start is None):
            raise ValueError('complete delta binding required')
        if base_sha is not None:
            if (cached is None or cached.session != session or cached.sha256 != base_sha
                    or cached.end != delta_start):
                raise PreviewBaseMissing()
            if not cached.start <= start < delta_start:
                raise ValueError('overlapping forward window required')
            result_count = delta_start - start + count
            if result_count not in (48000, 96000, MAX_WINDOW_SAMPLES):
                raise ValueError('bounded reconstructed window required')
            content = canonical_wav(cached.content[44 + (start - cached.start) * 2:] + content[44:])
            count = result_count
        if start + count > 115200000:
            raise ValueError('preview range exceeded')
        found = hashlib.sha256(content).hexdigest()
        if found != expected_sha:
            raise ValueError('reconstructed audio checksum mismatch')
        self.window = AudioWindow(session, start, content, found, now)
        return content

    def clear(self):
        self.window = None

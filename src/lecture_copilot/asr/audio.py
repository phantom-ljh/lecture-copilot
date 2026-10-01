import hashlib
import shutil
import subprocess
import wave
from pathlib import Path

from lecture_copilot.asr.models import AudioSource


class AudioError(Exception):
    pass


class ASRUnavailable(Exception):
    pass


class ASRTimeout(Exception):
    pass


class ASRFailed(Exception):
    pass


def inspect_audio(filename: str, content: bytes) -> tuple[AudioSource, str]:
    if not filename or len(filename) > 200 or any(c in filename for c in "/\\\x00"):
        raise AudioError("invalid audio filename")
    if not 0 < len(content) <= 16 * 1024 * 1024:
        raise AudioError("audio must be nonempty and at most 16 MiB")
    extension = Path(filename).suffix.lower()
    formats = {".wav": "wav", ".webm": "matroska", ".ogg": "ogg", ".m4a": "mov", ".mp4": "mov"}
    format_name = formats.get(extension)
    valid = (
        format_name == "wav"
        and content[:4] == b"RIFF"
        and content[8:12] == b"WAVE"
        or format_name == "matroska"
        and content[:4] == b"\x1aE\xdf\xa3"
        or format_name == "ogg"
        and content[:4] == b"OggS"
        or format_name == "mov"
        and content[4:8] == b"ftyp"
    )
    if not valid:
        raise AudioError("supported container header must match WAV/WebM/Ogg/M4A/MP4 extension")
    return AudioSource(
        filename=filename, size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest()
    ), format_name


def decode_audio(source: Path, destination: Path, format_name: str) -> float:
    executable = shutil.which("ffmpeg")
    if not executable:
        raise ASRUnavailable("install FFmpeg to decode audio")
    try:
        subprocess.run(
            [
                executable,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-xerror",
                "-threads",
                "1",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                format_name,
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-t",
                "301",
                "-c:a",
                "pcm_s16le",
                "-threads",
                "1",
                "-y",
                str(destination),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    except subprocess.TimeoutExpired as exc:
        raise ASRTimeout("audio decoding timed out") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise AudioError("audio could not be completely decoded") from exc
    try:
        with wave.open(str(destination), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
            if (
                not 0 < duration <= 300
                or audio.getnchannels() != 1
                or audio.getsampwidth() != 2
                or audio.getframerate() != 16000
            ):
                raise AudioError("decoded audio must be 0–300 seconds")
        return duration
    except (OSError, wave.Error) as exc:
        raise AudioError("invalid decoded audio") from exc

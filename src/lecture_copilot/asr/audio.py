import hashlib
import os
import shutil
import struct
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


def _copy_capture_pcm(source: Path, destination: Path) -> float | None:
    """Only the exact canonical capture layout; all other containers use FFmpeg."""
    try:
        with source.open('rb') as stream:
            header = stream.read(44)
            fmt = b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 16000, 32000, 2, 16)
            if (len(header) != 44 or header[:4] != b'RIFF' or header[8:12] != b'WAVE'
                    or header[12:36] != fmt or header[36:40] != b'data'):
                return None
            size = struct.unpack_from('<I', header, 40)[0]
            if (not 0 < size <= 300 * 16000 * 2 or size % 2
                    or struct.unpack_from('<I', header, 4)[0] != size + 36
                    or os.fstat(stream.fileno()).st_size != size + 44):
                return None
            if destination.exists() and source.samefile(destination):
                raise AudioError('source and decoded destination must differ')
            with destination.open('wb') as output:
                output.write(header)
                remaining = size
                while remaining:
                    block = stream.read(min(65536, remaining))
                    if not block:
                        raise AudioError('canonical audio changed during decoding')
                    output.write(block)
                    remaining -= len(block)
                if stream.read(1):
                    raise AudioError('canonical audio changed during decoding')
            return size / 2 / 16000
    except OSError as exc:
        raise AudioError('canonical audio could not be read or saved') from exc


def decode_audio(source: Path, destination: Path, format_name: str) -> float:
    if format_name == 'wav':
        duration = _copy_capture_pcm(source, destination)
        if duration is not None:
            return duration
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

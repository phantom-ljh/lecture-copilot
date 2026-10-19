"""Private pipe worker: keep model weights, never keep transcript sessions."""

import json
import os
from functools import partial
from multiprocessing.connection import Connection
from pathlib import Path

from lecture_copilot.asr.audio import ASRUnavailable, AudioError
from lecture_copilot.asr.hint_policy import ASRHintsUnsupported
from lecture_copilot.asr.models import ASRDecodingHints, AudioSource
from lecture_copilot.asr.provider import FasterWhisperProvider


def process_job(directory: Path, provider):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get('operation') == 'warmup':
        if manifest != {'operation': 'warmup'}:
            raise ValueError('warmup must not contain user audio or context')
        provider.warmup()
        return json.dumps({'warmup': 'ready'})
    options = {}
    if manifest.get("preview_start_sample") is not None:
        options["preview_start_sample"] = manifest["preview_start_sample"]
    if manifest.get("decoding_hints") is not None:
        options["decoding_hints"] = ASRDecodingHints.model_validate(manifest["decoding_hints"])
    result = provider.transcribe(
        directory / "normalized.wav",
        AudioSource.model_validate(manifest["source"]),
        manifest["duration"],
        manifest["language"],
        **options,
    )
    serialized = result.model_dump_json()
    if len(serialized.encode()) > 2 * 1024 * 1024:
        raise ValueError("ASR output exceeds budget")
    return serialized


def serve_worker(connection: Connection, model_path: Path, provider_factory=FasterWhisperProvider):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    # Native/provider diagnostics must not leak private audio or local paths to server output.
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    provider = None
    try:
        while True:
            request = json.loads(connection.recv_bytes(2048))
            directory = Path(request["directory"])
            retire = False
            try:
                if provider is None:
                    provider = provider_factory(model_path)
                serialized = process_job(directory, provider)
            except ASRHintsUnsupported:
                serialized = json.dumps({"error": "unsupported_hints"})
            except AudioError:
                serialized = json.dumps({"error": "unsupported_language"})
            except ASRUnavailable:
                serialized = json.dumps({"error": "unavailable"})
                retire = True
            except Exception:  # noqa: BLE001 - provider/native boundary, safe error labels only.
                serialized = json.dumps({"error": "failed"})
                retire = True
            (directory / "result.json").write_text(serialized, encoding="utf-8")
            connection.send_bytes(request["request_id"].encode("ascii"))
            # Per-job objects disappear before waiting; only the model survives.
            del request, directory, serialized
            if retire:
                return
    except (EOFError, OSError, ValueError, KeyError, TypeError):
        return
    finally:
        connection.close()


def serve_aligned_preview_worker(connection: Connection, model_path: Path):
    """Only experimental preview opts into native words; stable workers stay unchanged."""
    serve_worker(connection, model_path,
                 provider_factory=partial(FasterWhisperProvider, include_words=True))


def serve_text_formal_worker(connection: Connection, model_path: Path):
    """Keep beam5 and native VAD; opt in only for explicit short English input."""
    serve_worker(connection, model_path,
                 provider_factory=partial(FasterWhisperProvider, short_text_decode=True))


def serve_fast_preview_worker(connection: Connection, model_path: Path):
    serve_worker(connection, model_path,
                 provider_factory=partial(FasterWhisperProvider, temperature_zero=True))


def serve_fast_aligned_preview_worker(connection: Connection, model_path: Path):
    serve_worker(connection, model_path,
                 provider_factory=partial(FasterWhisperProvider, temperature_zero=True, include_words=True))



def serve_balanced_preview_worker(connection: Connection, model_path: Path, *,
                                  include_words=False, temperature_zero=False):
    """Preview-only beam3, preserving independently selected alignment/fallback policy."""
    serve_worker(connection, model_path, provider_factory=partial(FasterWhisperProvider,
        beam_size=3, include_words=include_words, temperature_zero=temperature_zero))



def serve_threaded_preview_worker(connection: Connection, model_path: Path, *,
                                  beam_size=3, include_words=False, temperature_zero=False):
    """Explicit four-thread preview profile; stable workers remain at two threads."""
    serve_worker(connection, model_path, provider_factory=partial(FasterWhisperProvider,
        cpu_threads=4, beam_size=beam_size, include_words=include_words,
        temperature_zero=temperature_zero))



def serve_alignment_first_preview_worker(connection: Connection, model_path: Path, *,
                                         beam_size=3, cpu_threads=2, include_words=False,
                                         temperature_zero=False):
    """Align rolling nine-second previews on the initial decode; no stable-worker change."""
    serve_worker(connection, model_path, provider_factory=partial(FasterWhisperProvider,
        preview_alignment_first=True, cpu_threads=cpu_threads, beam_size=beam_size,
        include_words=include_words, temperature_zero=temperature_zero))


def serve_text_preview_worker(connection: Connection, model_path: Path, *,
                              beam_size=3, cpu_threads=2, include_words=False,
                              temperature_zero=False, alignment_first=True):
    """Opt-in short English text decoding; aligned words remain independently selected."""
    serve_worker(connection, model_path, provider_factory=partial(FasterWhisperProvider,
        short_text_decode=True, preview_alignment_first=alignment_first,
        cpu_threads=cpu_threads, beam_size=beam_size, include_words=include_words,
        temperature_zero=temperature_zero))

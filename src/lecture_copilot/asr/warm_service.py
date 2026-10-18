"""One lazy, serialized, killable ASR process per application lifespan."""

import json
import multiprocessing
import threading
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker


class WarmTranscriptionService(IsolatedTranscriptionService):
    def __init__(self, model_path: Path | None, timeout_seconds: int = 180, *, worker_target=serve_worker):
        super().__init__(model_path, timeout_seconds)
        self._context = multiprocessing.get_context("spawn")
        self._target = worker_target
        self._process = None
        self._connection = None
        self._lock = threading.Lock()
        self._closed = False

    def warmup(self):
        """Load and initialize the same killable worker used by subsequent requests."""
        with self._lock:
            if self._closed or self.model_path is None:
                raise ASRUnavailable('configured open ASR service required for warmup')
            try:
                with TemporaryDirectory(prefix='lecture-warmup-') as temporary:
                    directory = Path(temporary)
                    (directory / 'manifest.json').write_text(json.dumps({'operation': 'warmup'}))
                    self._run_worker(directory)
                    path = directory / 'result.json'
                    if path.stat().st_size > 1024:
                        raise ValueError('invalid warmup receipt')
                    value = json.loads(path.read_bytes())
                    if value == {'error': 'unavailable'}:
                        raise ASRUnavailable('ASR warmup unavailable')
                    if value != {'warmup': 'ready'}:
                        raise ASRFailed('ASR warmup failed')
            except (ASRFailed, ASRTimeout, ASRUnavailable):
                self._discard_worker()
                raise
            except (OSError, ValueError, TypeError) as error:
                self._discard_worker()
                raise ASRFailed('invalid ASR warmup receipt') from error

    def transcribe(self, filename: str, content: bytes, language: str, *,
                   decoding_hints=None, preview_start_sample=None):
        with self._lock:
            if self._closed:
                raise ASRUnavailable("transcription service is closed")
            options = ({"preview_start_sample": preview_start_sample}
                       if preview_start_sample is not None else {})
            return super().transcribe(filename, content, language, decoding_hints=decoding_hints, **options)

    def _discard_worker(self, *, graceful=False):
        process, connection = self._process, self._connection
        self._process = self._connection = None
        if connection is not None:
            connection.close()
        if process is not None:
            # Pipe EOF lets an idle worker exit normally, including native/library cleanup.
            process.join(timeout=2 if graceful else 0.2)
            if process.is_alive():
                process.terminate()
                process.join(timeout=1)
                if process.is_alive():
                    process.kill()
            process.join(timeout=5)
            if process.is_alive():
                # Keep ownership if the OS could not reap it; never create a second worker.
                self._process = process
                raise ASRFailed("ASR worker could not be reaped")
            process.close()

    def _start_worker(self):
        if self._process is not None and self._process.is_alive():
            if self._connection is None:
                raise ASRFailed("previous ASR worker could not be reaped")
            return
        self._discard_worker()
        parent, child = self._context.Pipe(duplex=True)
        process = self._context.Process(
            target=self._target, args=(child, self.model_path), daemon=True, name="lecture-asr"
        )
        try:
            process.start()
        except (OSError, RuntimeError) as exc:
            parent.close()
            process.close()
            raise ASRFailed("ASR worker could not start") from exc
        finally:
            child.close()
        self._process, self._connection = process, parent

    def _run_worker(self, directory: Path):
        admission = getattr(self, 'native_admission', None)
        try:
            with admission() if admission is not None else nullcontext():
                self._exchange_job(directory)
        except TimeoutError as error:
            raise ASRTimeout('ASR lane admission exceeded budget') from error

    def _exchange_job(self, directory: Path):
        self._start_worker()
        request_id = str(uuid4())
        try:
            self._connection.send_bytes(
                json.dumps({"directory": str(directory), "request_id": request_id}).encode()
            )
            if not self._connection.poll(self.timeout_seconds):
                raise ASRTimeout("ASR timed out")
            if self._connection.recv_bytes(64) != request_id.encode("ascii"):
                raise ASRFailed("invalid ASR worker acknowledgement")
        except (EOFError, OSError, ValueError) as exc:
            raise ASRFailed("ASR worker disconnected") from exc

    def close(self):
        with self._lock:
            self._closed = True
            self._discard_worker(graceful=True)

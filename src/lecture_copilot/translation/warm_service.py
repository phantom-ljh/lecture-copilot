"""One lazy, serialized, killable translation process per application lifespan."""

import json
import multiprocessing
import threading
from pathlib import Path
from uuid import uuid4

from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationTimeout,
    TranslationUnavailable,
)
from lecture_copilot.translation.service import IsolatedTranslationService
from lecture_copilot.translation.warm_worker import serve_worker


class WarmTranslationService(IsolatedTranslationService):
    def __init__(self, model_path: Path | None, timeout_seconds: int = 60, *, worker_target=serve_worker):
        super().__init__(model_path, timeout_seconds)
        self._context = multiprocessing.get_context("spawn")
        self._target = worker_target
        self._process = None
        self._connection = None
        self._lock = threading.Lock()
        self._closed = False

    def translate(self, text: str):
        with self._lock:
            if self._closed:
                raise TranslationUnavailable("translation service is closed")
            return super().translate(text)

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
                raise TranslationFailed("translation worker could not be reaped")
            process.close()

    def _start_worker(self):
        if self._process is not None and self._process.is_alive():
            if self._connection is None:
                raise TranslationFailed("previous translation worker could not be reaped")
            return
        self._discard_worker()
        parent, child = self._context.Pipe(duplex=True)
        process = self._context.Process(
            target=self._target, args=(child, self.model_path), daemon=True, name="lecture-translation"
        )
        try:
            process.start()
        except (OSError, RuntimeError) as exc:
            parent.close()
            process.close()
            raise TranslationFailed("translation worker could not start") from exc
        finally:
            child.close()
        self._process, self._connection = process, parent

    def _run_worker(self, directory: Path):
        self._start_worker()
        request_id = str(uuid4())
        try:
            self._connection.send_bytes(
                json.dumps({"directory": str(directory), "request_id": request_id}).encode()
            )
            if not self._connection.poll(self.timeout_seconds):
                raise TranslationTimeout("translation timed out")
            if self._connection.recv_bytes(64) != request_id.encode("ascii"):
                raise TranslationFailed("invalid translation worker acknowledgement")
        except (EOFError, OSError, ValueError) as exc:
            raise TranslationFailed("translation worker disconnected") from exc

    def close(self):
        with self._lock:
            self._closed = True
            self._discard_worker(graceful=True)

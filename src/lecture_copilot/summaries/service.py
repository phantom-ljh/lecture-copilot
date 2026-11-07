"""Killable local request worker with bounded, private input/output files."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.summaries.models import (
    MAX_RESULT_BYTES,
    SummaryFailed,
    SummaryInput,
    SummaryOutput,
    SummaryTimeout,
    SummaryUnavailable,
    validate_draft,
    validate_generated_language,
)
from lecture_copilot.summaries.provider import chat_payload, summary_available
from lecture_copilot.summaries.quality import validate_generated_terms


class IsolatedSummaryService:
    def __init__(self, endpoint, model_name, timeout_seconds=90):
        self.endpoint, self.model_name, self.timeout_seconds = endpoint, model_name, timeout_seconds

    def _run_worker(self, directory):
        subprocess.run([sys.executable, '-m', 'lecture_copilot.summaries.worker', str(directory)],
                       check=True, timeout=self.timeout_seconds,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def summarize(self, source):
        source = SummaryInput.model_validate_json(source.model_dump_json())
        if not summary_available(self.endpoint, self.model_name):
            raise SummaryUnavailable
        with TemporaryDirectory(prefix='lecture-summary-') as temporary:
            directory = Path(temporary)
            manifest = directory / 'manifest.json'
            manifest.write_text(json.dumps({'source': source.model_dump(mode='json'),
                'endpoint': self.endpoint, 'model_name': self.model_name,
                'timeout_seconds': self.timeout_seconds}), encoding='utf-8')
            manifest.chmod(0o600)
            try:
                self._run_worker(directory)
                result_file = directory / 'result.json'
                if not 0 < result_file.stat().st_size <= MAX_RESULT_BYTES:
                    raise SummaryFailed
                value = json.loads(result_file.read_text(encoding='utf-8'))
                if value.get('error') == 'timeout':
                    raise SummaryTimeout
                if value.get('error'):
                    raise SummaryFailed
                result = SummaryOutput.model_validate(value)
                if (result.input_sha256 != source.sha256 or result.engine != 'loopback-chat-v1'
                        or result.model_name != self.model_name
                        or result.request_sha256 != hashlib.sha256(chat_payload(source, self.model_name)).hexdigest()):
                    raise SummaryFailed
                validate_draft(result.draft, source)
                validate_generated_language(result.draft)
                validate_generated_terms(result.draft, source)
                return result
            except subprocess.TimeoutExpired as exc:
                raise SummaryTimeout from exc
            except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
                raise SummaryFailed from exc

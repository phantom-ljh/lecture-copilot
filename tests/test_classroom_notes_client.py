import json
import shutil
import subprocess
from pathlib import Path

import pytest
from test_capture_transcripts import FakeASR, closed_capture

from lecture_copilot.capture.notes import extract_chunk
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.notes.service import ExtractiveNotesService


def test_browser_client_matches_backend_evidence_and_resumes_safely(tmp_path):
    if not shutil.which('node'):
        pytest.skip('Node is required for classroom excerpt client checks')
    repository = SQLiteCaptureRepository(tmp_path / 'notes.db')
    capture = closed_capture(repository, 3)
    raws, notes = [], []
    for sequence, text in enumerate(['原句 <script>example</script>', '\u0085\u001c', '\ufeff']):
        result = FakeASR().transcribe(f'classroom-{capture.capture_id}-{sequence:03d}.wav',
                                     repository.audio(capture.capture_id, sequence), 'en')
        result.raw_text = text
        result.segments = [result.segments[0].model_copy(update={'text': text})]
        raw = repository.save_transcript(capture.capture_id, sequence, 'en', result)
        note = extract_chunk(repository, ExtractiveNotesService(), capture.capture_id, sequence, 'en', raw.result_sha256)
        raws.append(raw.model_dump(mode='json')); notes.append(note.model_dump(mode='json'))
    payload = {'record': capture.model_dump(mode='json'), 'raws': raws, 'notes': notes,
               'index': repository.notes_index(capture.capture_id, 'en').model_dump(mode='json'),
               'export': json.loads(repository.export_notes(capture.capture_id, 'en', 'json'))}
    result = subprocess.run(['node', 'tests/js/classroom_notes.cjs'],
                            cwd=Path(__file__).resolve().parents[1], input=json.dumps(payload),
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr

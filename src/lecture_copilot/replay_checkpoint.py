"""Private atomic progress snapshots, not resumable inference or endurance evidence."""
import copy
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

MAX_CHECKPOINT_BYTES = 4 * 1024 * 1024


class ReplayCheckpoint:
    def __init__(self, directory, audio_path, *, reference=None):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700)  # Never take ownership of an existing run.
        self.path = self.directory / 'latest.json'
        self.run_id = str(uuid4())
        self.reference = reference
        self.revision = 0
        self.failed = False
        self.audio_path = Path(audio_path)
        self.audio_verified = False
        with self.audio_path.open('rb') as stream:
            self.audio_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()

    def __call__(self, report):
        self.save(report)

    def save(self, report, *, final=False):
        snapshot = copy.deepcopy(report)
        original_status = snapshot['status']
        if not final and original_status == 'completed':
            snapshot['status'] = 'running'
        if not final:
            snapshot['cleanup_completed'] = False
            snapshot['all_chunks_translated'] = False
            for item in snapshot.get('chunks', []):
                if original_status == 'completed' and item['status'] == 'cancelled':
                    item['status'] = 'pending'
        completed = [item for item in snapshot.get('chunks', []) if item['status'] == 'completed']
        snapshot['completed_audio_seconds'] = sum(item['audio_seconds'] for item in completed)
        snapshot['translated_chunks'] = sum(item['translation_status'] == 'completed' for item in completed)
        if self.reference is not None:
            snapshot['caption_comparison'] = self.reference.snapshot()
        snapshot['checkpoint'] = {
            'schema_version': '1', 'kind': 'atomic-replay-progress', 'run_id': self.run_id,
            'revision': self.revision + 1, 'audio_sha256': self.audio_sha256,
            'run_finished': final, 'resume_supported': False,
            'audio_hash_verified_at_finish': final,
            'measurement_complete': final and original_status == 'completed'
                and not self.failed
                and snapshot.get('cleanup_completed') is True
                and snapshot['completed_audio_seconds'] == snapshot.get('input_audio_seconds'),
        }
        temporary = None
        try:
            if final:
                with self.audio_path.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != self.audio_sha256:
                        raise ValueError('replay source changed')
                self.audio_verified = True
            data = (json.dumps(snapshot, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()
            if len(data) > MAX_CHECKPOINT_BYTES:
                raise ValueError('checkpoint byte budget')
            with NamedTemporaryFile(dir=self.directory, prefix='.pending-', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self.revision += 1
        except (OSError, ValueError, TypeError):
            self.failed = True
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

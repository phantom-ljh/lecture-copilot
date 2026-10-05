"""Explicit local PCM corpus recognition with durable, source-verified receipts."""
import argparse
import hashlib
import io
import json
import math
import platform
import sqlite3
import time
import wave
from contextlib import contextmanager
from importlib.metadata import version
from itertools import chain
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import Field, model_validator

from lecture_copilot.asr.audio import (
    ASRFailed,
    ASRTimeout,
    ASRUnavailable,
    AudioError,
    inspect_audio,
)
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRun,
    EvaluationRuns,
    Prediction,
    StrictModel,
    evaluate,
    fingerprint,
    normalize,
    prediction_from_result,
    read_model,
)
from lecture_copilot.asr.models import ASRDecodingHints, TranscriptionResult

MAX_AUDIO_BYTES = 16 * 1024 * 1024
MAX_RECEIPT_BYTES = 2 * 1024 * 1024
MAX_STORE_BYTES = 64 * 1024 * 1024


class AudioFile(StrictModel):
    sample_id: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=500)

    @model_validator(mode='after')
    def relative_path(self):
        path = PurePosixPath(self.path)
        if (path.is_absolute() or any(p in ('', '.', '..') for p in self.path.split('/'))
                or any(c in self.path for c in '\\:\x00')):
            raise ValueError('audio paths must be relative POSIX paths without traversal')
        return self


class AudioFiles(StrictModel):
    schema_version: Literal['1'] = '1'
    files: list[AudioFile] = Field(min_length=1, max_length=128)


class CollectionPlan(StrictModel):
    run_id: str = Field(min_length=1, max_length=200)
    engine: str = Field(min_length=1, max_length=200)
    engine_version: str = Field(min_length=1, max_length=100)
    model_name: str = Field(min_length=1, max_length=200)
    model_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    assets_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    configuration_note: str = Field(min_length=1, max_length=500)
    timeout_seconds: int = Field(ge=10, le=600, strict=True)
    reuse_worker: bool = True
    python_version: str = Field(min_length=1, max_length=100)
    platform_system: str = Field(min_length=1, max_length=100)
    platform_machine: str = Field(min_length=1, max_length=100)
    decoding_hints: ASRDecodingHints | None = None


class CollectionHeader(StrictModel):
    schema_version: Literal['1'] = '1'
    kind: Literal['local_asr_collection'] = 'local_asr_collection'
    corpus_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    audio_files_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    plan: CollectionPlan


class Receipt(StrictModel):
    sequence: int = Field(ge=0, lt=128, strict=True)
    sample_id: str = Field(min_length=1, max_length=200)
    status: Literal['completed', 'failed', 'timeout']
    error_code: Literal['timeout', 'asr_failed', 'unavailable', 'invalid_result'] | None = None
    service_call_seconds: float = Field(ge=0, le=86400, allow_inf_nan=False, strict=True)
    result: TranscriptionResult | None = None

    @model_validator(mode='after')
    def outcome(self):
        if self.status == 'completed':
            if self.result is None or self.error_code is not None:
                raise ValueError('completed receipts need an original result')
        elif (self.result is not None or self.error_code is None
              or (self.status == 'timeout') != (self.error_code == 'timeout')):
            raise ValueError('failed receipts must have an explicit code without publishable text')
        return self


def read_audio(root: Path, item: AudioFile, sample) -> bytes:
    path = (root / item.path).resolve()
    if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() != '.wav':
        raise ValueError('audio must be a WAV file inside the selected root')
    with path.open('rb') as source:
        audio = source.read(MAX_AUDIO_BYTES + 1)
    identity, _ = inspect_audio(PurePosixPath(item.path).name, audio)
    if identity.sha256 != sample.audio_sha256:
        raise ValueError('audio hash does not match corpus')
    with wave.open(io.BytesIO(audio), 'rb') as handle:
        frames = handle.getnframes()
        if (handle.getnchannels() != 1 or handle.getsampwidth() != 2
                or handle.getframerate() != 16000 or handle.getcomptype() != 'NONE'
                or abs(frames / 16000 - sample.duration_seconds) > 1 / 16000
                or len(handle.readframes(frames)) != frames * 2):
            raise ValueError('audio must be complete 16 kHz mono PCM16 matching corpus duration')
    return audio


def verify_receipt(receipt, corpus, files, plan, sizes):
    receipt = Receipt.model_validate_json(receipt.model_dump_json())
    sample = corpus.samples[receipt.sequence]
    if receipt.sample_id != sample.sample_id:
        raise ValueError('receipt does not match corpus order')
    if receipt.status == 'completed':
        result = receipt.result
        if (result.engine != plan.engine or result.engine_version != plan.engine_version
                or result.model_name != plan.model_name or result.model_sha256 != plan.model_sha256
                or result.source.filename != PurePosixPath(files[sample.sample_id].path).name
                or result.source.size_bytes != sizes[sample.sample_id] or result.course is not None):
            raise ValueError('receipt source or model identity differs from pinned plan')
        if result.decoding_hints != plan.decoding_hints:
            raise ValueError('receipt decoding hints differ from pinned plan')
        prediction = prediction_from_result(sample, result)
        normalized = normalize(prediction.raw_text)
        if len(normalized.split()) > 2000 or len(normalized.replace(' ', '')) > 2000:
            raise ValueError('prediction exceeds scoring unit budget')
        return prediction
    return Prediction(sample_id=sample.sample_id, audio_sha256=sample.audio_sha256,
                      status=receipt.status)


def encode(model):
    data = model.model_dump_json().encode('utf-8')
    return data, hashlib.sha256(data).hexdigest()


@contextmanager
def collection_lock(directory):
    # The OS releases SQLite's lock on process exit, including an abrupt kill.
    # Receipts live in a separate database so each can commit while this lock is held.
    lock = sqlite3.connect(directory / 'collection-lock.sqlite3', timeout=0)
    try:
        lock.execute('CREATE TABLE IF NOT EXISTS lock (id INTEGER PRIMARY KEY)')
        lock.execute('BEGIN IMMEDIATE')
        yield
    finally:
        lock.close()


def safe_directory(directory):
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    allowed = {'collection-lock.sqlite3', 'collection-lock.sqlite3-journal',
               'receipts.sqlite3', 'receipts.sqlite3-journal',
               'runs.json', 'evidence.jsonl', 'report.json'}
    for path in directory.iterdir():
        if (path.name not in allowed and not (path.name.startswith('collection-export-') and path.suffix == '.tmp')
                or not path.is_file() or path.is_symlink()
                or path.stat().st_nlink != 1):
            raise ValueError('output must be an empty or dedicated collection directory')


def load_receipts(connection, corpus, files, header, sizes):
    if connection.execute('SELECT count(*) FROM receipts').fetchone()[0] > len(corpus.samples):
        raise ValueError('unexpected receipt count')
    used = connection.execute('SELECT coalesce(sum(length(data)),0) FROM receipts').fetchone()[0]
    if used > MAX_STORE_BYTES:
        raise ValueError('receipt collection exceeds budget')
    rows = connection.execute('SELECT sequence,data,sha256 FROM receipts ORDER BY sequence').fetchall()
    if len(rows) > len(corpus.samples):
        raise ValueError('unexpected receipt count')
    receipts = []
    for expected, (sequence, data, sha) in enumerate(rows):
        if (sequence != expected or not isinstance(data, bytes) or len(data) > MAX_RECEIPT_BYTES
                or hashlib.sha256(data).hexdigest() != sha):
            raise ValueError('receipt storage is corrupt')
        receipt = Receipt.model_validate_json(data)
        if receipt.sequence != sequence:
            raise ValueError('receipt position is corrupt')
        verify_receipt(receipt, corpus, files, header.plan, sizes)
        receipts.append(receipt)
    return receipts


def atomic_text(path, lines):
    temporary = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                prefix='collection-export-', suffix='.tmp', delete=False) as output:
            temporary = Path(output.name)
            for line in lines:
                output.write(line)
            output.flush()
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def collect(corpus, mapping, audio_root, output_directory, plan, service_factory, *, clock=time.perf_counter):
    corpus = EvaluationCorpus.model_validate_json(corpus.model_dump_json())
    mapping = AudioFiles.model_validate_json(mapping.model_dump_json())
    plan = CollectionPlan.model_validate_json(plan.model_dump_json())
    files = {item.sample_id: item for item in mapping.files}
    if len(files) != len(mapping.files) or set(files) != {s.sample_id for s in corpus.samples}:
        raise ValueError('audio mapping must identify each corpus sample exactly once')
    audio_root = Path(audio_root).resolve()
    # Validate every source before creating the service or spending inference time.
    for sample in corpus.samples:
        normalized = normalize(sample.reference)
        if len(normalized.split()) > 2000 or len(normalized.replace(' ', '')) > 2000:
            raise ValueError('reference exceeds scoring unit budget')
    sizes = {sample.sample_id: len(read_audio(audio_root, files[sample.sample_id], sample))
             for sample in corpus.samples}
    header = CollectionHeader(corpus_sha256=fingerprint(corpus), audio_files_sha256=fingerprint(mapping), plan=plan)
    output_directory = Path(output_directory).resolve()
    safe_directory(output_directory)
    with collection_lock(output_directory):
        for temporary in output_directory.glob('collection-export-*.tmp'):
            temporary.unlink()
        connection = sqlite3.connect(output_directory / 'receipts.sqlite3', timeout=0)
        service = None
        try:
            with connection:
                connection.execute('CREATE TABLE IF NOT EXISTS header (id INTEGER PRIMARY KEY CHECK(id=1),data BLOB NOT NULL,sha256 TEXT NOT NULL)')
                connection.execute('CREATE TABLE IF NOT EXISTS receipts (sequence INTEGER PRIMARY KEY,data BLOB NOT NULL,sha256 TEXT NOT NULL)')
                count, header_bytes = connection.execute(
                    'SELECT count(*),coalesce(sum(length(data)),0) FROM header').fetchone()
                if count > 1 or header_bytes > 256 * 1024:
                    raise ValueError('collection header exceeds budget')
                rows = connection.execute('SELECT data,sha256 FROM header LIMIT 2').fetchall()
                if not rows:
                    if connection.execute('SELECT count(*) FROM receipts').fetchone()[0]:
                        raise ValueError('collection header is missing')
                    data, sha = encode(header)
                    connection.execute('INSERT INTO header VALUES (1,?,?)', (data, sha))
                else:
                    data, sha = rows[0]
                    if (len(rows) != 1 or not isinstance(data, bytes) or len(data) > 256 * 1024
                            or hashlib.sha256(data).hexdigest() != sha
                            or CollectionHeader.model_validate_json(data) != header):
                        raise ValueError('collection settings changed or header is corrupt')
            receipts = load_receipts(connection, corpus, files, header, sizes)
            used_bytes = connection.execute('SELECT coalesce(sum(length(data)),0) FROM receipts').fetchone()[0]
            for sequence in range(len(receipts), len(corpus.samples)):
                sample = corpus.samples[sequence]
                audio = read_audio(audio_root, files[sample.sample_id], sample)
                filename = PurePosixPath(files[sample.sample_id].path).name
                if service is None:
                    service = service_factory()
                started = clock(); status, code, result = 'completed', None, None
                try:
                    if plan.decoding_hints is None:
                        result = service.transcribe(filename, audio, 'en')
                    else:
                        result = service.transcribe(filename, audio, 'en',
                                                    decoding_hints=plan.decoding_hints)
                    provisional = Receipt(sequence=sequence, sample_id=sample.sample_id,
                        status='completed', service_call_seconds=0.0, result=result)
                    verify_receipt(provisional, corpus, files, plan, sizes)
                    if result.source.size_bytes != len(audio):
                        raise ValueError('provider source size differs from exact audio bytes')
                except ASRTimeout:
                    status, code, result = 'timeout', 'timeout', None
                except ASRUnavailable:
                    status, code, result = 'failed', 'unavailable', None
                except (ASRFailed, AudioError):
                    status, code, result = 'failed', 'asr_failed', None
                except (ValueError, TypeError, AttributeError):
                    status, code, result = 'failed', 'invalid_result', None
                elapsed = clock() - started
                if not math.isfinite(elapsed) or not 0 <= elapsed <= 86400:
                    raise ValueError('invalid measured service time')
                receipt = Receipt(sequence=sequence, sample_id=sample.sample_id, status=status,
                                  error_code=code, result=result, service_call_seconds=elapsed)
                receipt = Receipt.model_validate_json(receipt.model_dump_json())
                data, sha = encode(receipt)
                if len(data) > MAX_RECEIPT_BYTES or used_bytes + len(data) > MAX_STORE_BYTES:
                    raise ValueError('receipt collection exceeds budget')
                with connection:
                    connection.execute('INSERT INTO receipts VALUES (?,?,?)', (sequence, data, sha))
                receipts.append(receipt)
                used_bytes += len(data)
                if code == 'unavailable':
                    raise ASRUnavailable('local ASR prerequisites unavailable; prefix preserved')
            predictions = [verify_receipt(r, corpus, files, plan, sizes) for r in receipts]
            run = EvaluationRun(run_id=plan.run_id, engine=plan.engine, engine_version=plan.engine_version,
                model_name=plan.model_name, model_sha256=plan.model_sha256,
                configuration_note=plan.configuration_note, predictions=predictions)
            runs = EvaluationRuns(runs=[run])
            atomic_text(output_directory / 'evidence.jsonl', chain([header.model_dump_json() + '\n'],
                (receipt.model_dump_json() + '\n' for receipt in receipts)))
            atomic_text(output_directory / 'runs.json', [runs.model_dump_json() + '\n'])
            report = evaluate(corpus, runs)
            atomic_text(output_directory / 'report.json', [json.dumps(report, ensure_ascii=False,
                                                                     allow_nan=False, indent=2) + '\n'])
            return runs
        finally:
            try:
                if service is not None:
                    service.close()
            finally:
                connection.close()


def local_plan(model, run_id, hardware_note, timeout, reuse, decoding_hints=None):
    model = model.resolve()
    required = ('model.bin', 'config.json', 'tokenizer.json')
    optional = ('preprocessor_config.json', 'vocabulary.json', 'vocabulary.txt')
    hashes = {}
    for name in (*required, *optional):
        path = model / name
        if name in optional and not path.exists():
            continue
        maximum = 4 * 1024 ** 3 if name == 'model.bin' else 8 * 1024 ** 2
        if not path.is_file() or not 0 < path.stat().st_size <= maximum:
            raise ValueError('configure a complete bounded local model directory')
        digest, used = hashlib.sha256(), 0
        with path.open('rb') as source:
            while block := source.read(1024 * 1024):
                used += len(block)
                if used > maximum:
                    raise ValueError('model asset grew beyond read budget')
                digest.update(block)
        hashes[name] = digest.hexdigest()
    assets = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return CollectionPlan(run_id=run_id, engine='faster-whisper', engine_version=version('faster-whisper'),
        model_name=model.name, model_sha256=hashes['model.bin'], assets_sha256=assets,
        configuration_note=f'assets={assets}; worker={"reuse" if reuse else "one-shot"}; '
            'CPU int8; threads=2; beam=5; VAD; independent chunks; hardware: ' + hardware_note,
        timeout_seconds=timeout, reuse_worker=reuse, python_version=platform.python_version(),
        platform_system=platform.system(), platform_machine=platform.machine(),
        decoding_hints=decoding_hints)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path); parser.add_argument('audio_files', type=Path)
    parser.add_argument('--audio-root', required=True, type=Path)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--hardware-note', required=True)
    parser.add_argument('--timeout', type=int, default=180)
    parser.add_argument('--one-shot', action='store_true')
    parser.add_argument('--decoding-hints', type=Path,
                        help='explicit private ASRDecodingHints JSON recipe; omitted by default')
    args = parser.parse_args()
    try:
        if args.output_dir.exists():
            for protected in (args.corpus, args.audio_files,
                              *([args.decoding_hints] if args.decoding_hints else [])):
                for name in ('receipts.sqlite3', 'collection-lock.sqlite3', 'runs.json', 'report.json', 'evidence.jsonl'):
                    destination = args.output_dir / name
                    if (destination.resolve() == protected.resolve()
                            or destination.exists() and destination.samefile(protected)):
                        raise ValueError('output cannot overwrite input manifests')
        corpus = read_model(args.corpus, EvaluationCorpus)
        files = read_model(args.audio_files, AudioFiles)
        hints = read_model(args.decoding_hints, ASRDecodingHints) if args.decoding_hints else None
        plan = local_plan(args.model, args.run_id, args.hardware_note, args.timeout,
                          not args.one_shot, hints)
        # Lazy imports: ordinary scoring never needs native ASR dependencies.
        from lecture_copilot.asr.service import IsolatedTranscriptionService
        from lecture_copilot.asr.warm_service import WarmTranscriptionService
        factory = WarmTranscriptionService if plan.reuse_worker else IsolatedTranscriptionService
        collect(corpus, files, args.audio_root, args.output_dir, plan,
                lambda: factory(args.model.resolve(), plan.timeout_seconds))
        print('collection complete: runs.json, report.json and private evidence.jsonl saved')
    except KeyboardInterrupt:
        parser.exit(130, 'collection interrupted; committed receipts can be resumed\n')
    except Exception:  # noqa: BLE001 - CLI boundary must not echo private native/validation errors.
        parser.exit(2, 'collection failed: invalid evidence, busy output or unavailable prerequisites\n')


if __name__ == '__main__':
    main()

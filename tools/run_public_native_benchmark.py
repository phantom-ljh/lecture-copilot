"""Explicit pinned public-media retest; no paid API or synthetic inference fallback."""
import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def native_execution_recorded(directory):
    """A report file alone is not evidence that an inference request completed."""
    for name in ('baseline', 'aligned'):
        try:
            report = json.loads((directory/f'{name}.json').read_text())
            if (report.get('scope') == 'native_staged_preview_loopback_tcp'
                    and any(item.get('source_binding_valid') is True
                            and type(item.get('asr_result_inference_seconds')) in (int, float)
                            and math.isfinite(item['asr_result_inference_seconds'])
                            and item['asr_result_inference_seconds'] >= 0
                            for item in report.get('items', []) if isinstance(item, dict))):
                return True
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return False


def acquire(url, target, expected_hash, expected_bytes, *, opener=None):
    if target.exists():
        with target.open('rb') as stream:
            found = hashlib.file_digest(stream, 'sha256').hexdigest()
        if target.stat().st_size == expected_bytes and found == expected_hash:
            return 'verified_cache'
        raise ValueError('existing acquisition checksum mismatch')
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + '.partial')
    deadline = time.monotonic() + 180
    try:
        if opener is None:
            # Enforce connection and wall-clock budgets outside proxy/socket libraries.
            # Small redirect responses can exceed a tiny final config.json.
            # Keep a bounded transport allowance, then require the exact final size/hash.
            subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                '--proto', '=https', '--proto-redir', '=https', '--connect-timeout', '15',
                '--max-time', '180', '--max-filesize', str(max(expected_bytes, 1024 * 1024)),
                '--output', str(partial), url], check=True, timeout=185,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            with partial.open('rb') as stream:
                digest_value = hashlib.file_digest(stream, 'sha256').hexdigest()
            if partial.stat().st_size != expected_bytes or digest_value != expected_hash:
                raise ValueError('download checksum mismatch')
            partial.rename(target)
            return 'downloaded_verified'
        digest, count = hashlib.sha256(), 0
        with opener(url, timeout=10) as response, partial.open('xb') as output:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError('acquisition deadline')
                block = response.read(1024 * 1024)
                if not block:
                    break
                count += len(block)
                if count > expected_bytes:
                    raise ValueError('acquisition byte budget')
                digest.update(block)
                output.write(block)
        if count != expected_bytes or digest.hexdigest() != expected_hash:
            raise ValueError('download checksum mismatch')
        partial.rename(target)
        return 'downloaded_verified'
    finally:
        # An interrupted download is never treated as a complete model or corpus file.
        partial.unlink(missing_ok=True)


def run(directory):
    source_file = ROOT/'benchmarks/public-caption-sources/mit-804-lecture2.json'
    source = json.loads(source_file.read_text())
    manifest = json.loads((ROOT/'benchmarks/public-caption-sources/mit-804-lecture2-acquisition.json').read_text())
    recipes = {}
    for filename in manifest['files']:
        path = filename['path']
        if path.startswith('models/faster-whisper-small/'):
            url = f"https://huggingface.co/{manifest['models']['asr_repo']}/resolve/{manifest['models']['asr_revision']}/{Path(path).name}"
        elif path.startswith('models/opus-mt-en-zh/'):
            url = f"https://huggingface.co/{manifest['models']['translation_repo']}/resolve/{manifest['models']['translation_revision']}/{Path(path).name}"
        else:
            url = source['media_url'] if path.endswith('video.mp4') else source['captions_url']
        recipes[path] = (url, filename['sha256'], filename['bytes'])
    report = {'scope': 'public_native_retest', 'source_id': source['source_id'],
              'status': 'incomplete', 'files': [], 'native_model_executed': False,
              'commercial_acceptance_verified': False, 'browser_latency_measured': False,
              'translation_semantics_verified': False}
    output = directory/'retest-status.json'
    if output.exists():
        raise ValueError('new run directory required; verified files can be copied into it')
    directory.mkdir(parents=True, exist_ok=True)
    stage = 'acquisition'
    current_path = None
    started = time.monotonic()
    def checkpoint():
        report.update(current_stage=stage, current_path=current_path,
                      elapsed_seconds=time.monotonic() - started)
        temporary = output.with_suffix('.json.partial')
        temporary.write_text(json.dumps(report, indent=2) + '\n')
        temporary.replace(output)
    try:
        for path, (url, digest, size) in recipes.items():
            current_path = path
            checkpoint()
            state = acquire(url, directory/path, digest, size)
            report['files'].append({'path': path, 'state': state, 'sha256': digest, 'bytes': size})
            checkpoint()
        stage = 'audio_extraction'
        current_path = None
        checkpoint()
        audio = directory/'sample.wav'
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i',
            str(directory/'public-corpus/mit-804-lecture2/video.mp4'), '-t', '120',
            '-ar', '16000', '-ac', '1', '-c:a', 'pcm_s16le', str(audio)],
            check=True, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        common = ['--audio', str(audio), '--asr-model', str(directory/'models/faster-whisper-small'),
                  '--translation-model', str(directory/'models/opus-mt-en-zh')]
        stage = 'native_preview'
        for name, extra in [('baseline', []), ('aligned', ['--word-agreement'])]:
            current_path = f'{name}.json'
            checkpoint()
            subprocess.run([sys.executable, str(ROOT/'tools/benchmark_preview_stream.py'), *common,
                '--source-id', source['source_id'], '--output', str(directory/f'{name}.json'), *extra],
                check=True, timeout=180, cwd=ROOT)
        stage = 'native_caption_comparison'
        current_path = 'caption-comparison.json'
        checkpoint()
        subprocess.run([sys.executable, str(ROOT/'tools/benchmark_short_cadence.py'), *common,
            '--captions', str(directory/'public-corpus/mit-804-lecture2/captions.vtt'),
            '--caption-source', str(source_file), '--output', str(directory/'caption-comparison.json')],
            check=True, timeout=900, cwd=ROOT)
        report.update(status='completed', native_model_executed=True)
    except KeyboardInterrupt:
        report.update(status='interrupted', failed_stage=stage, error_type='KeyboardInterrupt')
    except Exception as exc:  # noqa: BLE001 - save a private bounded failure record, never model fallback.
        report.update(status='blocked_or_failed', failed_stage=stage, error_type=type(exc).__name__)
        if isinstance(exc, subprocess.CalledProcessError):
            report['process_exit_code'] = exc.returncode
        # Preserve positive stage evidence without claiming that the whole retest passed.
    finally:
        report['native_model_executed'] = native_execution_recorded(directory)
        if report['status'] != 'completed':
            report['failed_path'] = current_path
        checkpoint()
    print(json.dumps({'status': report['status'], 'failed_stage': report.get('failed_stage')}))
    return 0 if report['status'] == 'completed' else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    raise SystemExit(run(parser.parse_args().directory.resolve()))

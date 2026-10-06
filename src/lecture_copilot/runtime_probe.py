"""Explicit local service smoke checks, separate from presence and classroom quality."""
import argparse
import hashlib
import io
import json
import platform
import time
import wave
from pathlib import Path

TEXT = 'Revenue increased from 100 to 120 dollars. No increase in costs was reported.'
MAX_AUDIO_BYTES = 1024 * 1024


def read_audio(path):
    path = Path(path)
    if not path.is_file():
        raise ValueError('regular audio file required')
    with path.open('rb') as stream:
        data = stream.read(MAX_AUDIO_BYTES + 1)
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError('audio exceeds budget')
    with wave.open(io.BytesIO(data), 'rb') as audio:
        frames = audio.getnframes()
        if (audio.getnchannels() != 1 or audio.getsampwidth() != 2
                or audio.getframerate() != 16000 or audio.getcomptype() != 'NONE'
                or not 0 < frames <= 30 * 16000
                or len(audio.readframes(frames)) != frames * 2):
            raise ValueError('complete 0–30 second mono 16 kHz PCM16 WAV required')
    return data, frames / 16000


def summary_source():
    from lecture_copilot.summaries.models import SummaryInput
    # Deliberately synthetic; this source never enters classroom storage.
    return SummaryInput(capture_id='00000000-0000-0000-0000-000000000000',
        requested_language='en', end_sequence=0, sources=[{
            'sequence': 0, 'transcript_sha256': hashlib.sha256(TEXT.encode()).hexdigest(),
            'audio_sha256': '0' * 64, 'start_sample': 0, 'sample_count': 16000,
            'detected_language': 'en', 'timestamp_recovery': False}], segments=[{
            'id': '0:0', 'sequence': 0, 'segment_index': 0, 'start_seconds': 0,
            'end_seconds': 1, 'text': TEXT}])


def call_service(feature, config, audio):
    """Use production services, including their source validation and killable workers."""
    if feature == 'asr':
        from lecture_copilot.asr.service import IsolatedTranscriptionService
        service = IsolatedTranscriptionService(config.asr_model_path, config.asr_timeout_seconds)
        try:
            result = service.transcribe('probe.wav', audio, 'en')
            return len(result.segments)
        finally:
            service.close()
    if feature == 'translation':
        from lecture_copilot.translation.service import IsolatedTranslationService
        result = IsolatedTranslationService(config.translation_model_path,
            config.translation_timeout_seconds).translate(TEXT)
        return len(result.translated_text)
    from lecture_copilot.summaries.service import IsolatedSummaryService
    result = IsolatedSummaryService(config.summary_endpoint, config.summary_model_name,
        config.summary_timeout_seconds).summarize(summary_source())
    return len(result.draft.points)


def repeated_translation(config, count):
    """Time explicit repeated calls through one owned service; stop on the first failure."""
    from lecture_copilot.translation.models import TranslationTimeout
    from lecture_copilot.translation.service import IsolatedTranslationService
    from lecture_copilot.translation.warm_service import WarmTranslationService
    factory = WarmTranslationService if config.translation_reuse_worker else IsolatedTranslationService
    if not isinstance(count, int) or not 2 <= count <= 5:
        raise ValueError("repeat count must be 2–5")
    service = factory(config.translation_model_path, config.translation_timeout_seconds)
    samples = []
    previous_process = None
    try:
        for index in range(count):
            item = {'call': index + 1, 'status': 'failed', 'service_seconds': None,
                    'output_units': None, 'worker_reused': False}
            started = time.monotonic()
            try:
                result = service.translate(TEXT)
                item['output_units'] = len(result.translated_text)
                item['status'] = 'completed'
                process = getattr(service, '_process', None)
                item['worker_reused'] = process is not None and process is previous_process
                previous_process = process
            except TranslationTimeout:
                item['status'] = 'timeout'
            except Exception:  # noqa: BLE001 - no native diagnostics, paths or generated text.
                item['status'] = 'failed'
            finally:
                item['service_seconds'] = round(time.monotonic() - started, 6)
            samples.append(item)
            if item['status'] != 'completed':
                break
        return samples
    finally:
        service.close()


def run(config, features, *, check_only=False, audio=None, audio_seconds=None, translation_runs=1):
    from lecture_copilot.asr.audio import ASRTimeout
    from lecture_copilot.setup_checks import build_report
    from lecture_copilot.summaries.models import SummaryTimeout
    from lecture_copilot.translation.models import TranslationTimeout
    if not 1 <= translation_runs <= 5:
        raise ValueError("translation call budget must be 1–5")
    presence = {item.id: item for item in build_report(config).components}
    components = []
    for feature in features:
        prerequisite = presence[feature]
        item = {'feature': feature, 'status': 'blocked' if not prerequisite.available else 'checked',
                'attempted': False, 'call_completed': False, 'service_seconds': None,
                'output_units': None, 'issues': [issue.code for issue in prerequisite.issues],
                'input_kind': 'supplied_audio' if feature == 'asr' else 'builtin_synthetic',
                'output_unit': {'asr': 'segments', 'translation': 'characters', 'summary': 'points'}[feature]}
        if prerequisite.available and not check_only:
            item['attempted'] = True
            started = time.monotonic()
            try:
                if feature == 'translation' and translation_runs > 1:
                    samples = repeated_translation(config, translation_runs)
                    item['repeated_calls'] = samples
                    item['configured_worker_reuse'] = config.translation_reuse_worker
                    item['output_units'] = samples[-1]['output_units']
                    item['status'] = samples[-1]['status']
                    item['call_completed'] = item['status'] == 'completed'
                else:
                    item['output_units'] = call_service(feature, config, audio)
                    item['status'], item['call_completed'] = 'completed', True
            except (ASRTimeout, TranslationTimeout, SummaryTimeout):
                item['status'] = 'timeout'
            except Exception:  # noqa: BLE001 - suppress private native/validation diagnostics.
                item['status'] = 'failed'
            finally:
                item['service_seconds'] = round(time.monotonic() - started, 6)
        components.append(item)
    return {'schema_version': '1', 'scope': 'local_service_smoke_only', 'check_only': check_only,
            'environment': {'python': platform.python_version(), 'os': platform.system(),
                            'architecture': platform.machine()},
            'audio_seconds': audio_seconds, 'quality_verified': False, 'microphone_tested': False,
            'live_pipeline_tested': False, 'components': components,
            'note': '调用完成仅证明本次短输入可处理；不证明输出准确、课堂吞吐或麦克风可用。'}


def main(argv=None):
    parser = argparse.ArgumentParser(description='显式试运行本地模型；不下载模型或写入课程数据。')
    parser.add_argument('--feature', action='append', required=True,
                        choices=['asr', 'translation', 'summary'], help='只测试所选功能，可重复。')
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--audio', type=Path, help='ASR 输入：有权使用的 0–30 秒单声道 16 kHz PCM16 WAV。')
    parser.add_argument('--check-only', action='store_true', help='仅检查配置；不加载模型或联系摘要服务。')
    parser.add_argument('--translation-runs', type=int, default=1,
                        help='仅翻译：连续调用 1–5 次，对比首次加载和后续调用；不代表课堂速度。')
    args = parser.parse_args(argv)
    try:
        features = list(dict.fromkeys(args.feature))
        if not 1 <= args.translation_runs <= 5 or (args.translation_runs > 1 and features != ['translation']):
            raise ValueError('repeated calls require translation only and a bounded count')
        if (args.audio is not None and 'asr' not in features
                or 'asr' in features and not args.check_only and args.audio is None):
            raise ValueError('audio must be supplied for explicit ASR inference only')
        from lecture_copilot.config import Settings
        config = Settings()
        if args.profile is not None:
            from lecture_copilot.profile import apply
            config, _ = apply(config, args.profile)
        audio, duration = read_audio(args.audio) if args.audio is not None else (None, None)
        report = run(config, features, check_only=args.check_only, audio=audio, audio_seconds=duration,
                     translation_runs=args.translation_runs)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False))
        expected = 'checked' if args.check_only else 'completed'
        return int(any(item['status'] != expected for item in report['components']))
    except KeyboardInterrupt:
        print(json.dumps({'error': 'interrupted', 'message': '试运行已中断；未保存课堂数据。'}, ensure_ascii=False))
        return 130
    except Exception:  # noqa: BLE001 - no private paths, configuration or native exceptions.
        print(json.dumps({'error': 'invalid_probe_input',
                          'message': '无法开始试运行；请检查配置和音频格式，未输出私有内容。'}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

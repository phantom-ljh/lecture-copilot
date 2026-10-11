"""Bounded local audio replay through production services, without classroom storage."""
import argparse
import io
import json
import time
import wave
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

from lecture_copilot.capture.translations import eligibility

RATE = 16000
MAX_FRAMES = RATE * 3600
MAX_BYTES = MAX_FRAMES * 2 + 1024 * 1024


@contextmanager
def open_audio(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('bounded regular WAV required')
    with wave.open(str(path), 'rb') as audio:
        if (audio.getnchannels() != 1 or audio.getsampwidth() != 2
                or audio.getframerate() != RATE or audio.getcomptype() != 'NONE'
                or not 0 < audio.getnframes() <= MAX_FRAMES):
            raise ValueError('one hour maximum mono 16 kHz PCM16 WAV required')
        yield audio


def wav_chunk(pcm):
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(pcm)
    return stream.getvalue()


def repeat_frames(source_frames, repeat):
    if (type(repeat) is not int or not 1 <= repeat <= 360
            or not 0 < source_frames <= MAX_FRAMES
            or source_frames * repeat > MAX_FRAMES
            or repeat > 1 and source_frames < RATE):
        raise ValueError('repeat budget or minimum duration invalid')
    return source_frames * repeat


def run(audio, asr, translator, *, overlap_translation=False, **options):
    if overlap_translation:
        from lecture_copilot.classroom_overlap_benchmark import run as overlap
        return overlap(audio, asr, translator, **options)
    report = _run_serial(audio, asr, translator, **options)
    report['scheduling_policy'] = 'serial'
    return report


def _run_serial(audio, asr, translator, *, chunk_seconds=15, paced=False, repeat=1,
        clock=time.monotonic, wait=time.sleep, progress=None, checkpoint=None):
    """Services are caller-owned; clock and wait injection supports deterministic tests."""
    if chunk_seconds not in (10, 15, 30):
        raise ValueError('unsupported cadence')
    source_frames = audio.getnframes()
    frames = repeat_frames(source_frames, repeat)
    report = {'schema_version': '1', 'scope': 'local_service_audio_replay',
              'scheduling_policy': 'serial',
              'paced': paced, 'chunk_seconds': chunk_seconds, 'input_audio_seconds': frames / RATE,
              'source_audio_seconds': source_frames / RATE, 'repeat_count': repeat,
              'repeated_input': repeat > 1, 'representative_classroom_verified': False,
              'quality_verified': False, 'classroom_endurance_verified': False, 'microphone_tested': False, 'browser_pipeline_tested': False,
              'status': 'completed', 'chunks': [], 'cleanup_completed': False,
              'note': '源结束到服务完成的延迟不含浏览器、保存与界面；快速模式延迟为串行到达模拟。'}
    started = clock()
    processed = 0
    input_position = 0
    simulated_finish = 0.0
    try:
        if checkpoint is not None:
            checkpoint(report)
        while processed < frames:
            count = min(chunk_seconds * RATE, frames - processed)
            parts = []
            remaining = count
            while remaining:
                if input_position == source_frames:
                    audio.rewind()
                    input_position = 0
                take = min(remaining, source_frames - input_position)
                block = audio.readframes(take)
                if len(block) != take * 2:
                    raise ValueError('truncated audio')
                parts.append(block)
                input_position += take
                remaining -= take
            pcm = b''.join(parts)
            arrival = (processed + count) / RATE
            if paced:
                remaining = started + arrival - clock()
                if remaining > 0:
                    wait(remaining)
            item = {'sequence': len(report['chunks']), 'audio_seconds': count / RATE,
                    'asr_seconds': None, 'translation_seconds': None, 'translation_status': 'not_attempted',
                    'asr_completion_elapsed_seconds': None, 'observed_asr_completion_delay_seconds': None,
                    'status': 'failed'}
            report['chunks'].append(item)
            job_started = clock()
            stage_started = clock()
            stage = 'asr'
            try:
                result = asr.transcribe('benchmark.wav', wav_chunk(pcm), 'en')
                item['asr_seconds'] = round(clock() - stage_started, 6)
                timing = getattr(result, 'decode_timing', None)
                if timing is not None:
                    item['native_decode_timing'] = timing.model_dump()
                item['asr_completion_elapsed_seconds'] = round(clock() - started, 6)
                item['observed_asr_completion_delay_seconds'] = round(max(0, clock() - started - arrival), 6) if paced else None
                selected = eligibility(SimpleNamespace(result=result))
                item['translation_status'] = selected
                if selected == 'pending':
                    stage = 'translation'
                    stage_started = clock()
                    translated = translator.translate(result.raw_text)
                    if translated.source_text != result.raw_text:
                        raise ValueError('translation source mismatch')
                    item['translation_seconds'] = round(clock() - stage_started, 6)
                    item['translation_status'] = 'completed'
                    if hasattr(translated, 'chunks'):
                        item['translation_decode_recovery_chunks'] = sum(
                            getattr(chunk, 'decode_recovery', None) is not None
                            for chunk in translated.chunks)
                    del translated
                del result
                item['status'] = 'completed'
            except KeyboardInterrupt:
                item['status'] = 'interrupted'
                report['status'] = 'interrupted'
            except Exception:  # noqa: BLE001 - no input, path or native diagnostics in report.
                item['failed_stage'] = stage
                report['status'] = 'failed'
            finally:
                if item['status'] != 'completed':
                    item[f'{stage}_seconds'] = round(clock() - stage_started, 6)
                    if stage == 'translation':
                        item['translation_status'] = item['status']
                elapsed = clock() - job_started
                item['processing_seconds'] = round(elapsed, 6)
                item['completion_elapsed_seconds'] = round(clock() - started, 6)
                simulated_finish = max(arrival, simulated_finish) + elapsed
                item['simulated_completion_delay_seconds'] = round(simulated_finish - arrival, 6)
                item['observed_completion_delay_seconds'] = round(max(0, clock() - started - arrival), 6) if paced else None
            if checkpoint is not None:
                checkpoint(report)
            if item['status'] != 'completed':
                break
            processed += count
            if progress is not None:
                progress(len(report['chunks']))
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
    except Exception:  # noqa: BLE001 - bounded audio read and safe error classification.
        report['status'] = 'failed'
    report['completed_audio_seconds'] = processed / RATE
    report['elapsed_seconds'] = round(clock() - started, 6)
    completed = [c for c in report['chunks'] if c['status'] == 'completed']
    processing = sum(c['processing_seconds'] for c in completed)
    report['processing_over_audio_ratio'] = round(processing / (processed / RATE), 6) if processed else None
    report['chunks_slower_than_audio'] = sum(c['processing_seconds'] > c['audio_seconds'] for c in completed)
    report['max_simulated_completion_delay_seconds'] = max(
        (c['simulated_completion_delay_seconds'] for c in completed), default=None)
    report['max_observed_completion_delay_seconds'] = max(
        (c['observed_completion_delay_seconds'] for c in completed), default=None) if paced else None
    report['max_observed_asr_completion_delay_seconds'] = max(
        (c['observed_asr_completion_delay_seconds'] for c in report['chunks']
         if c['observed_asr_completion_delay_seconds'] is not None), default=None) if paced else None
    report['translated_chunks'] = sum(c['translation_status'] == 'completed' for c in report['chunks'])
    report['all_chunks_translated'] = (report['status'] == 'completed' and
                                     report['translated_chunks'] == len(report['chunks']))
    return report


def services(config, stack):
    from lecture_copilot.asr.service import IsolatedTranscriptionService
    from lecture_copilot.asr.warm_service import WarmTranscriptionService
    from lecture_copilot.translation.service import IsolatedTranslationService
    from lecture_copilot.translation.warm_service import WarmTranslationService
    asr_type = WarmTranscriptionService if config.asr_reuse_worker else IsolatedTranscriptionService
    translation_type = WarmTranslationService if config.translation_reuse_worker else IsolatedTranslationService
    asr = asr_type(config.asr_model_path, config.asr_timeout_seconds)
    stack.callback(asr.close)
    translator = translation_type(config.translation_model_path, config.translation_timeout_seconds)
    stack.callback(translator.close)
    return asr, translator


def main(argv=None):
    parser = argparse.ArgumentParser(description='本地录音持续识别/翻译测试；不下载模型、不保存课堂文字。')
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--audio', type=Path, required=True, help='最长一小时、单声道 16 kHz PCM16 WAV')
    parser.add_argument('--output', type=Path, required=True, help='新 JSON 报告；不覆盖已有文件')
    parser.add_argument('--chunk-seconds', type=int, choices=(10, 15, 30), default=15)
    parser.add_argument('--repeat', type=int, default=1, help='重复录音 1–360 次，总音频最多一小时；非代表性课堂样本')
    parser.add_argument('--overlap-translation', action='store_true', help='实验：各阶段一个调用，翻译时识别下一段；需本机比较')
    parser.add_argument('--paced', action='store_true', help='按原始时长投放音频；一小时音频至少运行一小时')
    parser.add_argument('--captions', type=Path, help='可选官方英文 WebVTT；不把字幕作为识别提示')
    parser.add_argument('--caption-source', type=Path, help='字幕来源清单，绑定字幕 SHA256 与署名')
    parser.add_argument('--caption-offset', type=float, default=0, help='WAV 起点在原字幕中的秒数')
    parser.add_argument('--checkpoint-dir', type=Path, help='新目录：逐段原子保存无文字进度；不支持断点续跑')
    args = parser.parse_args(argv)
    try:
        from lecture_copilot.config import Settings
        from lecture_copilot.profile import apply
        from lecture_copilot.setup_checks import build_report
        config, _ = apply(Settings(), args.profile)
        prerequisites = [c for c in build_report(config).components if c.id in ('asr', 'translation')]
        if not all(c.available for c in prerequisites):
            print(json.dumps({'status': 'blocked', 'issues': {
                c.id: [i.code for i in c.issues] for c in prerequisites}}, ensure_ascii=False))
            return 2
        with open_audio(args.audio) as audio:
            repeat_frames(audio.getnframes(), args.repeat)
            if args.checkpoint_dir is not None and (args.checkpoint_dir.exists()
                    or args.output.resolve().is_relative_to(args.checkpoint_dir.resolve())):
                raise ValueError('new checkpoint directory separate from output required')
            if bool(args.captions) != bool(args.caption_source) or (args.caption_offset and not args.captions):
                raise ValueError('caption source and captions required together')
            args.caption_reference = None
            if args.captions:
                if args.repeat != 1:
                    raise ValueError('caption comparison requires natural, unrepeated audio')
                from lecture_copilot.classroom_caption_reference import load
                args.caption_reference = load(args.captions, args.caption_source,
                    audio.getnframes(), args.chunk_seconds, args.caption_offset)
                import hashlib
                with args.audio.open('rb') as stream:
                    args.caption_reference.source['replay_audio_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
            return execute(config, audio, args)
    except KeyboardInterrupt:
        print('{"status":"interrupted","report_saved":false}')
        return 130
    except Exception:  # noqa: BLE001 - do not print local paths or private configuration.
        print('{"status":"invalid_input_or_output","report_saved":false}')
        return 2


def execute(config, audio, args):
    with args.output.open('x', encoding='utf-8') as output:
        report = {'status': 'failed', 'cleanup_completed': False}
        checkpoint = None
        try:
            if getattr(args, 'checkpoint_dir', None) is not None:
                from lecture_copilot.replay_checkpoint import ReplayCheckpoint
                checkpoint = ReplayCheckpoint(args.checkpoint_dir, args.audio,
                    reference=getattr(args, 'caption_reference', None))
            with ExitStack() as stack:
                asr, translator = services(config, stack)
                reference = getattr(args, 'caption_reference', None)
                if reference is not None:
                    from lecture_copilot.classroom_caption_reference import ScoringASR
                    asr = ScoringASR(asr, reference)
                report = run(audio, asr, translator, chunk_seconds=args.chunk_seconds, paced=args.paced, repeat=args.repeat,
                             overlap_translation=args.overlap_translation,
                             checkpoint=checkpoint,
                             progress=lambda n: print(f'已完成 {n} 段。', flush=True))
            report['cleanup_completed'] = True
            report['worker_reuse'] = {'asr': config.asr_reuse_worker,
                                      'translation': config.translation_reuse_worker}
        except KeyboardInterrupt:
            report['status'] = 'interrupted'
        except Exception:  # noqa: BLE001 - worker construction/cleanup is also a private boundary.
            report['status'] = 'failed'
        if getattr(args, 'caption_reference', None) is not None:
            report['caption_comparison'] = args.caption_reference.snapshot()
        if checkpoint is not None:
            report['replay_audio_sha256'] = checkpoint.audio_sha256
            report['checkpoint_write_failed'] = checkpoint.failed
            try:
                checkpoint.save(report, final=True)
            except (OSError, ValueError, TypeError):
                report['checkpoint_write_failed'] = True
                report['status'] = 'failed'
            report['checkpoint_audio_verified'] = checkpoint.audio_verified
        json.dump(report, output, ensure_ascii=False, allow_nan=False, indent=2)
        output.write('\n')
    print(json.dumps({'status': report['status'], 'report_saved': True}, ensure_ascii=False))
    return 130 if report['status'] == 'interrupted' else int(report['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())

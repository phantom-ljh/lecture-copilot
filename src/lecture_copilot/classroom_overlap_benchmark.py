"""Bounded two-stage local replay; no durable receipts or browser equivalence claim."""
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from lecture_copilot.capture.translations import eligibility


def chunks(audio, seconds, repeat):
    from lecture_copilot.classroom_benchmark import RATE, repeat_frames, wav_chunk
    source_frames = audio.getnframes()
    frames = repeat_frames(source_frames, repeat)
    position = processed = 0
    while processed < frames:
        count = min(seconds * RATE, frames - processed)
        parts, remaining = [], count
        while remaining:
            if position == source_frames:
                audio.rewind()
                position = 0
            take = min(remaining, source_frames - position)
            block = audio.readframes(take)
            if len(block) != take * 2:
                raise ValueError('truncated audio')
            parts.append(block)
            position += take
            remaining -= take
        processed += count
        yield count / RATE, processed / RATE, wav_chunk(b''.join(parts))


def translate(translator, text, clock):
    started = clock()
    state = 'completed'
    recovered = None
    try:
        value = translator.translate(text)
        if value.source_text != text:
            raise ValueError('translation source mismatch')
        if hasattr(value, 'chunks'):
            recovered = sum(getattr(chunk, 'decode_recovery', None) is not None
                            for chunk in value.chunks)
    except KeyboardInterrupt:
        state = 'interrupted'
    except Exception:  # noqa: BLE001 - never export text or exception diagnostics.
        state = 'failed'
    finished = clock()
    return state, finished - started, started, finished, recovered


def run(audio, asr, translator, *, chunk_seconds=15, paced=False, repeat=1,
        clock=time.monotonic, wait=time.sleep, progress=None, checkpoint=None):
    from lecture_copilot.classroom_benchmark import RATE, repeat_frames
    if chunk_seconds not in (10, 15, 30):
        raise ValueError('unsupported cadence')
    frames = repeat_frames(audio.getnframes(), repeat)
    report = {'schema_version': '1', 'scope': 'local_service_audio_replay',
        'scheduling_policy': 'bounded-two-stage-overlap', 'paced': paced,
        'chunk_seconds': chunk_seconds, 'input_audio_seconds': frames / RATE,
        'source_audio_seconds': audio.getnframes() / RATE, 'repeat_count': repeat,
        'repeated_input': repeat > 1, 'representative_classroom_verified': False,
        'quality_verified': False, 'classroom_endurance_verified': False,
        'microphone_tested': False, 'browser_pipeline_tested': False,
        'status': 'completed', 'chunks': [], 'cleanup_completed': False,
        'note': '各阶段最多一个调用、另留一段待翻译原文；非浏览器持久化调度。快速模式不模拟课堂到达延迟。'}
    started = clock()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='lecture-replay-translation')
    flight = None

    def finish():
        nonlocal flight
        if flight is None:
            return
        future, item, arrival = flight
        state, seconds, stage_started, finished, recovered = future.result()
        flight = None
        item['translation_seconds'] = round(seconds, 6)
        item['translation_queue_wait_seconds'] = round(max(0, stage_started - started - item['asr_completion_elapsed_seconds']), 6)
        item['translation_status'] = item['status'] = state
        if state == 'completed' and recovered is not None:
            item['translation_decode_recovery_chunks'] = recovered
        item['service_work_seconds'] = round(item['asr_seconds'] + seconds, 6)
        item['completion_elapsed_seconds'] = round(finished - started, 6)
        item['observed_completion_delay_seconds'] = round(max(0, finished - started - arrival), 6) if paced else None
        if state != 'completed':
            item['failed_stage'] = 'translation'
            if report['status'] == 'completed':
                report['status'] = state
        if checkpoint is not None:
            checkpoint(report)
        if state == 'completed' and progress is not None:
            progress(sum(c['status'] == 'completed' for c in report['chunks']))

    try:
        if checkpoint is not None:
            checkpoint(report)
        for duration, arrival, data in chunks(audio, chunk_seconds, repeat):
            if flight is not None and flight[0].done():
                finish()
            if report['status'] != 'completed':
                break
            if paced:
                # Short waits allow a failed translation to stop paced replay promptly.
                while started + arrival > clock():
                    wait(min(1, started + arrival - clock()))
                    if flight is not None and flight[0].done():
                        finish()
                    if report['status'] != 'completed':
                        break
            if report['status'] != 'completed':
                break
            current = {'sequence': len(report['chunks']), 'audio_seconds': duration,
                'asr_seconds': None, 'asr_status': 'not_attempted',
                'translation_seconds': None, 'translation_status': 'not_attempted',
                'translation_queue_wait_seconds': None,
                'service_work_seconds': None, 'asr_completion_elapsed_seconds': None,
                'observed_asr_completion_delay_seconds': None,
                'completion_elapsed_seconds': None, 'observed_completion_delay_seconds': None,
                'status': 'cancelled'}
            report['chunks'].append(current)
            stage_started = clock()
            try:
                result = asr.transcribe('benchmark.wav', data, 'en')
                finished = clock()
                current['asr_seconds'] = round(finished - stage_started, 6)
                timing = getattr(result, 'decode_timing', None)
                if timing is not None:
                    current['native_decode_timing'] = timing.model_dump()
                current['asr_status'] = 'completed'
                current['asr_completion_elapsed_seconds'] = round(finished - started, 6)
                current['observed_asr_completion_delay_seconds'] = round(max(0, finished - started - arrival), 6) if paced else None
                selected = eligibility(SimpleNamespace(result=result))
            except KeyboardInterrupt:
                current['status'] = current['asr_status'] = report['status'] = 'interrupted'
                current['failed_stage'] = 'asr'
                current['asr_seconds'] = round(clock() - stage_started, 6)
                break
            except Exception:  # noqa: BLE001 - bounded private error boundary.
                current['status'] = current['asr_status'] = report['status'] = 'failed'
                current['failed_stage'] = 'asr'
                current['asr_seconds'] = round(clock() - stage_started, 6)
                break
            if checkpoint is not None:
                checkpoint(report)
            # Holding this result applies backpressure instead of queueing all raw text.
            finish()
            if report['status'] != 'completed':
                del result
                break
            current['translation_status'] = selected
            if selected == 'pending':
                flight = executor.submit(translate, translator, result.raw_text, clock), current, arrival
            else:
                current['status'] = 'completed'
                current['service_work_seconds'] = current['asr_seconds']
                current['completion_elapsed_seconds'] = round(clock() - started, 6)
                current['observed_completion_delay_seconds'] = round(max(0, clock() - started - arrival), 6) if paced else None
                if checkpoint is not None:
                    checkpoint(report)
                if progress is not None:
                    progress(sum(c['status'] == 'completed' for c in report['chunks']))
            del result
        finish()
    except KeyboardInterrupt:
        report['status'] = 'interrupted'
    except Exception:  # noqa: BLE001 - bounded reader / progress failure.
        report['status'] = 'failed'
    finally:
        # Caller must not close the service while its translation call still owns it.
        executor.shutdown(wait=True, cancel_futures=True)
        outcome = report['status']
        try:
            finish()
        except KeyboardInterrupt:
            report['status'] = 'interrupted'
        except Exception:  # noqa: BLE001 - still preserve a private partial report.
            report['status'] = 'failed'
        if outcome != 'completed':
            report['status'] = outcome
    completed = [c for c in report['chunks'] if c['status'] == 'completed']
    report['completed_audio_seconds'] = sum(c['audio_seconds'] for c in completed)
    report['elapsed_seconds'] = round(clock() - started, 6)
    work = sum((c['asr_seconds'] or 0) + (c['translation_seconds'] or 0) for c in report['chunks'])
    report['attempted_audio_seconds'] = sum(c['audio_seconds'] for c in report['chunks'])
    report['asr_completed_audio_seconds'] = sum(c['audio_seconds'] for c in report['chunks'] if c['asr_status'] == 'completed')
    report['service_work_over_audio_ratio'] = round(work / report['attempted_audio_seconds'], 6) if report['attempted_audio_seconds'] else None
    report['translated_chunks'] = sum(c['translation_status'] == 'completed' for c in report['chunks'])
    report['all_chunks_translated'] = (report['status'] == 'completed' and
        report['translated_chunks'] == len(report['chunks']) and bool(report['chunks']))
    report['max_observed_completion_delay_seconds'] = max(
        (c['observed_completion_delay_seconds'] for c in completed), default=None) if paced else None
    report['max_observed_asr_completion_delay_seconds'] = max(
        (c['observed_asr_completion_delay_seconds'] for c in report['chunks']
         if c['observed_asr_completion_delay_seconds'] is not None), default=None) if paced else None
    return report

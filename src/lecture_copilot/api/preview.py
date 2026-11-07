import json
from functools import partial
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.requests import ClientDisconnect
from starlette.responses import StreamingResponse

from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.api.transcription import limiter as transcription_limiter
from lecture_copilot.api.translation import limiter as translation_limiter
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.capture.preview import MAX_PREVIEW_BYTES, PreviewBusy, PreviewResult
from lecture_copilot.capture.preview_audio_buffer import PreviewBaseMissing
from lecture_copilot.capture.preview_priority import PreviewPriorityGate
from lecture_copilot.config import settings

PREVIEW_SEND_TIMEOUT_SECONDS = 5
priority_gate = PreviewPriorityGate()


def require_preview_capacity():
    # Called on the event loop, immediately before admission: do not queue stale
    # provisional audio or update its delta base while formal inference is busy.
    busy = settings.enable_preview_formal_priority and any(
        limiter.borrowed_tokens or limiter.statistics().tasks_waiting
        for limiter in (transcription_limiter, translation_limiter)
    )
    if priority_gate.blocked(busy, settings.preview_formal_wait_seconds):
        raise PreviewBusy()


class PreviewStreamResponse(StreamingResponse):
    """Keep admission through disconnect and the shielded translation worker."""

    def __init__(self, content, admission):
        super().__init__(content, media_type='application/x-ndjson',
                         headers={'X-Accel-Buffering': 'no'})
        self.admission = admission

    async def __call__(self, scope, receive, send):
        async def bounded_send(message):
            # A connected peer can stop reading without reporting a disconnect.
            # Bound transport backpressure, not native inference: cancellation of
            # a shielded worker must still finish before admission is released.
            try:
                with anyio.fail_after(PREVIEW_SEND_TIMEOUT_SECONDS):
                    await send(message)
            except TimeoutError as error:
                raise ClientDisconnect() from error

        try:
            await super().__call__(scope, receive, bounded_send)
        finally:
            self.admission.__exit__(None, None, None)


def frame(event, value):
    return json.dumps({'event': event, 'value': value.model_dump(mode='json')},
                      ensure_ascii=False, separators=(',', ':')) + '\n'


router = APIRouter(prefix='/audio', tags=['provisional captions'], route_class=PrivateRoute)


def get_preview_runtime(request: Request):
    runtime = getattr(request.app.state, 'preview_runtime', None)
    if runtime is None:
        raise HTTPException(503, 'provisional captions are not enabled on this server')
    return runtime


@router.post('/preview', response_model=PreviewResult)
async def preview_audio(request: Request, runtime: Annotated[object, Depends(get_preview_runtime)],
                        start_sample: Annotated[int, Query(ge=0, le=115152000)] = 0,
                        translate: bool = False, stream: bool = False,
                        preview_session: UUID | None = None,
                        window_sha256: Annotated[str | None, Query(pattern=r'^[0-9a-f]{64}$')] = None,
                        base_sha256: Annotated[str | None, Query(pattern=r'^[0-9a-f]{64}$')] = None,
                        delta_start_sample: Annotated[int | None, Query(ge=0, le=115152000)] = None,
                        previous_source_sha256: Annotated[str | None, Query(pattern=r'^[0-9a-f]{64}$')] = None,
                        previous_text_sha256: Annotated[str | None, Query(pattern=r'^[0-9a-f]{64}$')] = None):
    if request.headers.get('content-type', '').split(';')[0] != 'audio/wav':
        raise HTTPException(415, 'canonical PCM WAV required')
    data = bytearray()
    try:
        with anyio.fail_after(5):
            async for block in request.stream():
                if len(data) + len(block) > MAX_PREVIEW_BYTES:
                    raise HTTPException(413, 'provisional audio exceeds budget')
                data.extend(block)
        require_preview_capacity()
        if not stream:
            with runtime.admission():
                content = runtime.prepare_audio(bytes(data), start_sample, preview_session,
                                                window_sha256, base_sha256, delta_start_sample,
                                                previous_source_sha256, previous_text_sha256)
                return await anyio.to_thread.run_sync(partial(runtime.process, content, start_sample, translate))
        admission = runtime.admission()
        admission.__enter__()
        try:
            content = runtime.prepare_audio(bytes(data), start_sample, preview_session,
                                            window_sha256, base_sha256, delta_start_sample,
                                                previous_source_sha256, previous_text_sha256)
            initial = await anyio.to_thread.run_sync(partial(runtime.transcribe, content, start_sample))

            async def stages():
                yield frame('transcript', initial)
                final = await anyio.to_thread.run_sync(partial(runtime.translate, initial, translate))
                yield frame('completed', final)

            response = PreviewStreamResponse(stages(), admission)
        except BaseException:
            admission.__exit__(None, None, None)
            raise
        return response
    except PreviewBaseMissing as exc:
        raise HTTPException(409, 'preview base unavailable; resend current complete window once') from exc
    except PreviewBusy as exc:
        raise HTTPException(429, 'preview busy; skip stale audio',
                            headers={'Retry-After': '1'}) from exc
    except (ValueError, AudioError) as exc:
        raise HTTPException(422, 'invalid provisional audio') from exc
    except (TimeoutError, ASRTimeout) as exc:
        raise HTTPException(504, 'preview exceeded time limit') from exc
    except ASRUnavailable as exc:
        raise HTTPException(503, 'preview model unavailable') from exc
    except ASRFailed as exc:
        raise HTTPException(502, 'preview failed') from exc

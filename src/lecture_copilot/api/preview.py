from functools import partial
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable, AudioError
from lecture_copilot.capture.preview import MAX_PREVIEW_BYTES, PreviewBusy, PreviewResult

router = APIRouter(prefix='/audio', tags=['provisional captions'], route_class=PrivateRoute)


def get_preview_runtime(request: Request):
    runtime = getattr(request.app.state, 'preview_runtime', None)
    if runtime is None:
        raise HTTPException(503, 'provisional captions are not enabled on this server')
    return runtime


@router.post('/preview', response_model=PreviewResult)
async def preview_audio(request: Request, runtime: Annotated[object, Depends(get_preview_runtime)],
                        start_sample: Annotated[int, Query(ge=0, le=115152000)] = 0,
                        translate: bool = False):
    if request.headers.get('content-type', '').split(';')[0] != 'audio/wav':
        raise HTTPException(415, 'canonical PCM WAV required')
    data = bytearray()
    try:
        with anyio.fail_after(5):
            async for block in request.stream():
                if len(data) + len(block) > MAX_PREVIEW_BYTES:
                    raise HTTPException(413, 'provisional audio exceeds budget')
                data.extend(block)
        with runtime.admission():
            return await anyio.to_thread.run_sync(partial(runtime.process, bytes(data), start_sample, translate))
    except PreviewBusy as exc:
        raise HTTPException(429, 'preview busy; skip stale audio') from exc
    except (ValueError, AudioError) as exc:
        raise HTTPException(422, 'invalid provisional audio') from exc
    except (TimeoutError, ASRTimeout) as exc:
        raise HTTPException(504, 'preview exceeded time limit') from exc
    except ASRUnavailable as exc:
        raise HTTPException(503, 'preview model unavailable') from exc
    except ASRFailed as exc:
        raise HTTPException(502, 'preview failed') from exc

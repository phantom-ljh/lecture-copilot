"""Explicit experimental server-only online ASR; no capture or archive mutation."""
from functools import partial
from typing import Annotated
from uuid import UUID

import anyio
from fastapi import APIRouter, HTTPException, Query, Request

from lecture_copilot.api.preview import require_preview_capacity
from lecture_copilot.api.private import PrivateRoute
from lecture_copilot.asr.online import (
    MAX_PACKETS,
    MAX_STREAM_SAMPLES,
    ZERO_CHAIN,
    OnlineBusy,
    OnlineConflict,
    OnlineFailed,
    OnlineTimeout,
    OnlineUnavailable,
    Packet,
)
from lecture_copilot.capture.preview import PreviewBusy

router = APIRouter(prefix='/audio', tags=['experimental online ASR'], route_class=PrivateRoute)


@router.post('/online')
async def online_audio(request: Request, session: UUID,
        sequence: Annotated[int, Query(ge=0, lt=MAX_PACKETS)],
        start_sample: Annotated[int, Query(ge=0, le=MAX_STREAM_SAMPLES)],
        previous_chain_sha256: Annotated[str, Query(pattern=r'^[0-9a-f]{64}$')] = ZERO_CHAIN,
        finish: bool = False):
    service = getattr(request.app.state, 'online_asr_service', None)
    if service is None:
        raise HTTPException(503, 'experimental online ASR is not configured')
    if (request.headers.get('content-type', '').lower() != 'audio/pcm'
            or request.headers.get('x-audio-format') != 's16le-16000-mono'):
        raise HTTPException(415, 'explicit mono 16 kHz signed little-endian PCM required')
    data = bytearray()
    try:
        with anyio.fail_after(5):
            async for block in request.stream():
                if len(data) + len(block) > 32000:
                    raise HTTPException(413, 'online packet exceeds one-second budget')
                data.extend(block)
        packet = Packet(str(session), sequence, start_sample, bytes(data),
                        previous_chain_sha256, finish).validate()
        require_preview_capacity()
        value = await anyio.to_thread.run_sync(partial(service.accept, packet))
        return value
    except (OnlineBusy, PreviewBusy) as error:
        raise HTTPException(429, 'online ASR busy; retain the unacknowledged packet',
                            headers={'Retry-After': '1'}) from error
    except OnlineConflict as error:
        raise HTTPException(409, 'online stream prefix mismatch or expired; explicitly restart with a fresh session') from error
    except (ValueError, TypeError) as error:
        raise HTTPException(422, 'invalid bounded online PCM packet') from error
    except (TimeoutError, OnlineTimeout) as error:
        raise HTTPException(504, 'online ASR exceeded deadline; decoder state was discarded') from error
    except OnlineUnavailable as error:
        raise HTTPException(503, 'verified online model or pinned runtime unavailable') from error
    except OnlineFailed as error:
        raise HTTPException(502, 'online ASR failed; decoder state was discarded') from error

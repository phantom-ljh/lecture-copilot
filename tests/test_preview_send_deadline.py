"""Backpressure must not leave the single preview admission occupied forever."""
import asyncio

import anyio
import pytest
from starlette.requests import ClientDisconnect

from lecture_copilot.api import preview as api
from lecture_copilot.capture.preview import PreviewBusy
from test_preview_stream import runtime


@pytest.mark.parametrize('spec', ['2.3', '2.4'])
@pytest.mark.parametrize('blocked_frame', [0, 1, 2, 3])
def test_nonreading_peer_releases_preview_and_next_request_can_run(
        monkeypatch, spec, blocked_frame):
    monkeypatch.setattr(api, 'PREVIEW_SEND_TIMEOUT_SECONDS', .02, raising=False)
    value = runtime()
    sent, cancelled = [], []

    async def run():
        admission = value.admission()
        admission.__enter__()

        async def stages():
            yield 'transcript\n'
            yield 'completed\n'

        async def send(message):
            # The lease remains exclusive until send has stopped using it.
            with pytest.raises(PreviewBusy), value.admission():
                pass
            sent.append(message)
            if len(sent) - 1 == blocked_frame:
                try:
                    await anyio.sleep_forever()
                finally:
                    cancelled.append(True)

        async def receive():
            await anyio.sleep_forever()  # TCP remains open; no disconnect notification.

        with anyio.fail_after(.5):
            with pytest.raises(ClientDisconnect):
                await api.PreviewStreamResponse(stages(), admission)(
                    {'type': 'http', 'asgi': {'spec_version': spec}}, receive, send)
        assert len(sent) == blocked_frame + 1 and cancelled == [True]
        with value.admission():
            pass

    asyncio.run(run())


@pytest.mark.parametrize('spec', ['2.3', '2.4'])
def test_send_budget_does_not_time_out_inference_or_entire_stream(monkeypatch, spec):
    monkeypatch.setattr(api, 'PREVIEW_SEND_TIMEOUT_SECONDS', .02, raising=False)
    value = runtime()
    sent = []

    async def run():
        admission = value.admission()
        admission.__enter__()

        async def stages():
            yield 'transcript\n'
            # This represents translation still owning the exclusive worker.
            # It may outlast the transport budget without a premature release.
            await anyio.sleep(.05)
            with pytest.raises(PreviewBusy), value.admission():
                pass
            yield 'completed\n'

        async def send(message):
            sent.append(message)

        async def receive():
            await anyio.sleep_forever()

        await api.PreviewStreamResponse(stages(), admission)(
            {'type': 'http', 'asgi': {'spec_version': spec}}, receive, send)
        assert [m.get('body') for m in sent if m['type'] == 'http.response.body'] == [
            b'transcript\n', b'completed\n', b'']
        with value.admission():
            pass

    asyncio.run(run())

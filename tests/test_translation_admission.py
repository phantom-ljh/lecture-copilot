import threading

import anyio
import httpx
import pytest
from test_capture_translations import FakeTranslator, prepared

from lecture_copilot.api import translation as api
from lecture_copilot.api.capture import get_capture_repository
from lecture_copilot.capture.repository import SQLiteCaptureRepository
from lecture_copilot.main import app


async def until(predicate):
    with anyio.fail_after(3):
        while not predicate():
            await anyio.sleep(.001)


def fresh(monkeypatch, wait=2):
    monkeypatch.setattr(api, 'limiter', anyio.CapacityLimiter(1))
    monkeypatch.setattr(api, 'admission', anyio.CapacityLimiter(2))
    monkeypatch.setattr(api, 'MAX_QUEUE_WAIT_SECONDS', wait)


@pytest.mark.asyncio
async def test_one_running_one_waiting_third_rejected_and_recovery(monkeypatch):
    fresh(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    calls, results = [], {}

    def job(text):
        calls.append(text)
        if text == 'first':
            entered.set()
            assert release.wait(4)

    async def run(name):
        try:
            async with api.translation_slot():
                await anyio.to_thread.run_sync(job, name)
            results[name] = 200
        except api.HTTPException as e:
            results[name] = e.status_code
            assert e.headers['Retry-After'] == '1'

    async with anyio.create_task_group() as group:
        group.start_soon(run, 'first')
        try:
            await until(entered.is_set)
            group.start_soon(run, 'second')
            await until(lambda: api.limiter.statistics().tasks_waiting == 1)
            await run('third')
            assert results['third'] == 429 and calls == ['first']
        finally:
            release.set()
    assert calls == ['first', 'second']
    await run('after')
    assert results['after'] == 200
    assert api.admission.borrowed_tokens == api.limiter.borrowed_tokens == 0


@pytest.mark.asyncio
async def test_wait_deadline_never_starts_job_and_releases_admission(monkeypatch):
    fresh(monkeypatch, .02)
    owner = object()
    api.limiter.acquire_on_behalf_of_nowait(owner)
    try:
        with pytest.raises(api.HTTPException) as error:
            async with api.translation_slot():
                pytest.fail('expired waiter entered native work')
        assert error.value.status_code == 429
        assert api.admission.borrowed_tokens == 0
        assert api.limiter.statistics().tasks_waiting == 0
    finally:
        api.limiter.release_on_behalf_of(owner)
    async with api.translation_slot():
        pass


@pytest.mark.asyncio
async def test_cancelled_waiter_releases_only_its_reservation(monkeypatch):
    fresh(monkeypatch)
    scope = anyio.CancelScope()
    async def waiter():
        with scope:
            async with api.translation_slot():
                pytest.fail('cancelled waiter started')
    async with api.limiter:
        async with anyio.create_task_group() as group:
            group.start_soon(waiter)
            await until(lambda: api.admission.borrowed_tokens == 1)
            scope.cancel()
        assert api.admission.borrowed_tokens == 0
        assert api.limiter.borrowed_tokens == 1


@pytest.mark.asyncio
async def test_running_worker_holds_slot_through_scope_cancellation(monkeypatch):
    fresh(monkeypatch)
    entered, release = threading.Event(), threading.Event()
    scope = anyio.CancelScope()
    def job():
        entered.set()
        assert release.wait(4)
    async def run():
        with scope:
            async with api.translation_slot():
                await anyio.to_thread.run_sync(job)
    async with anyio.create_task_group() as group:
        group.start_soon(run)
        try:
            await until(entered.is_set)
            scope.cancel()
            await anyio.sleep(.02)
            assert api.admission.borrowed_tokens == api.limiter.borrowed_tokens == 1
        finally:
            release.set()
    assert api.admission.borrowed_tokens == api.limiter.borrowed_tokens == 0


@pytest.mark.asyncio
async def test_worker_failure_releases_slot(monkeypatch):
    fresh(monkeypatch)
    def fail():
        raise RuntimeError('fixture')
    with pytest.raises(RuntimeError):
        async with api.translation_slot():
            await anyio.to_thread.run_sync(fail)
    async with api.translation_slot():
        pass
    assert api.admission.borrowed_tokens == 0


@pytest.mark.asyncio
async def test_routes_share_bound_preserve_saved_source_and_cache(tmp_path, monkeypatch):
    fresh(monkeypatch)
    repository = SQLiteCaptureRepository(tmp_path / 'sessions.db')
    capture, raw = prepared(repository, count=1)
    fake = FakeTranslator()
    monkeypatch.setitem(app.dependency_overrides, api.get_translation_service, lambda: fake)
    monkeypatch.setitem(app.dependency_overrides, get_capture_repository, lambda: repository)
    path = f'/api/v1/captures/{capture.capture_id}/chunks/0/translation'
    payload = {'language':'en','source_transcript_sha256':raw.result_sha256}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        owners = [object(), object()]
        for owner in owners:
            api.admission.acquire_on_behalf_of_nowait(owner)
        try:
            for url, data in [('/api/v1/translation/translate', {'text':'original'}), (path,payload)]:
                response = await client.post(url,json=data)
                assert response.status_code == 429 and response.headers['Retry-After'] == '1'
                assert 'no-store' in response.headers['Cache-Control']
            assert not fake.calls and repository.translation(capture.capture_id,0,'en') is None
            assert repository.transcript(capture.capture_id,0,'en') == raw
        finally:
            for owner in owners:
                api.admission.release_on_behalf_of(owner)
        response = await client.post(path,json=payload)
        assert response.status_code == 200 and len(fake.calls) == 1
        for owner in owners:
            api.admission.acquire_on_behalf_of_nowait(owner)
        try:
            cached = await client.post(path,json=payload)
            assert cached.status_code == 200 and cached.json() == response.json()
            assert len(fake.calls) == 1
        finally:
            for owner in owners:
                api.admission.release_on_behalf_of(owner)


@pytest.mark.asyncio
async def test_translation_execution_does_not_join_default_thread_queue(monkeypatch):
    fresh(monkeypatch)
    pool = anyio.to_thread.current_default_thread_limiter()
    owners = [object() for _ in range(int(pool.total_tokens))]
    for owner in owners:
        pool.acquire_on_behalf_of_nowait(owner)
    try:
        with anyio.fail_after(1):
            result = await api.translate_text(api.TranslationRequest(text='original'), FakeTranslator())
        assert result.source_text == 'original'
    finally:
        for owner in owners:
            pool.release_on_behalf_of(owner)

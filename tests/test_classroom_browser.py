"""Real microphone/worklet capture plus deterministic network/lifecycle fault injection."""
# ruff: noqa: F811
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest
from test_capture import wav
from test_ui_browser import page, playwright, server  # noqa: F401


def start(page):
    # Observe the controller without adding a production test hook.
    page.evaluate("""() => {
      const Base = window.LectureClassroomCapture;
      window.LectureClassroomCapture = class extends Base {
        constructor(...args) { super(...args); window.testCapture = this; }
      };
    }""")
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    page.locator("#classroom-title").fill("Browser classroom")
    page.locator("#classroom-start").click()
    page.wait_for_function("() => window.testCapture?.phase === 'recording'")


def inject(page, samples=1600):
    page.evaluate("""count => {
      const data = new Int16Array(count); data.fill(123);
      window.testCapture.node.port.onmessage({data: {type: 'samples', buffer: data.buffer}});
    }""", samples)


def finish(page):
    page.locator("#classroom-stop").click()
    page.wait_for_function("() => window.testCapture?.phase === 'done'")
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()


def reopen(page, identifier):
    page.locator("#classroom-refresh").click()
    page.wait_for_function("id => !!document.querySelector(`#classroom-saved option[value='${id}']`)", arg=identifier)
    page.locator("#classroom-saved").select_option(identifier)
    page.locator("#classroom-open").click()
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("Browser classroom")


def test_real_worklet_crosses_segment_boundary_saves_tail_and_replays_after_refresh(page):
    segment_seconds = int(page.locator('#classroom-segment-seconds').input_value())
    start(page)
    playwright.expect(page.locator("#record-start")).to_be_disabled()
    page.wait_for_function("() => window.testCapture.saved.chunk_count >= 1", timeout=45000)
    identifier = page.evaluate("window.testCapture.id")
    finish(page)
    record = page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}").json()
    assert record["state"] == "completed" and record["chunk_count"] == 2
    assert record["chunks"][0]["sample_count"] == segment_seconds * 16000
    assert record["chunks"][1]["sample_count"] > 0
    audio = page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0/audio").body()
    assert hashlib.sha256(audio).hexdigest() == record["chunks"][0]["sha256"]
    assert len(audio) == 44 + segment_seconds * 16000 * 2
    page.reload(); reopen(page, identifier)
    page.locator("#classroom-chunks button").first.click()
    playwright.expect(page.locator("#classroom-audio-output")).to_be_visible()
    page.wait_for_function("seconds => document.getElementById('classroom-player').duration === seconds",
                           arg=segment_seconds)
    with page.expect_download() as download:
        page.locator("#classroom-audio-download").click()
    assert hashlib.sha256(Path(download.value.path()).read_bytes()).hexdigest() == record["chunks"][0]["sha256"]


@pytest.mark.parametrize('reconciliation_failure', [False, True])
def test_lost_upload_acknowledgement_preserves_audio_on_auto_or_manual_retry(page, reconciliation_failure):
    start(page)
    page.evaluate("""failReconciliation => {
      const fetchOriginal = window.fetch; let dropped = false, failedRead = false;
      window.fetch = async (...args) => {
        if (failReconciliation && dropped && !failedRead
            && String(args[0]).endsWith('/' + window.testCapture.id) && !args[1]?.method) {
          failedRead = true; throw new TypeError('reconciliation unavailable');
        }
        const response = await fetchOriginal(...args);
        if (!dropped && String(args[0]).includes('/chunks/0') && args[1]?.method === 'PUT') {
          dropped = true; throw new TypeError('lost acknowledgement');
        }
        return response;
      };
    }""", reconciliation_failure)
    inject(page)
    if reconciliation_failure:
        page.wait_for_function("() => window.testCapture.failed && window.testCapture.phase === 'pending' && !window.testCapture.pumping")
    else:
        page.wait_for_function("() => window.testCapture.saved.chunk_count === 1 && !window.testCapture.pumping")
        assert page.evaluate('window.testCapture.phase') == 'recording'
        assert page.evaluate('window.testCapture.failed') is False
    identifier = page.evaluate("window.testCapture.id")
    assert page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}").json()["chunk_count"] == 1
    if reconciliation_failure:
        playwright.expect(page.locator("#classroom-retry")).to_be_enabled()
        assert page.evaluate("window.testCapture.stream") is None
        page.locator("#classroom-retry").click()
    else:
        finish(page)
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    record = page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}").json()
    assert record["state"] == ("interrupted" if reconciliation_failure else "completed")
    assert record["chunks"][0]["sample_count"] == 1600
    assert page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0/audio").body() == wav()


def test_backpressure_stops_microphone_and_retains_bounded_queue(page):
    start(page)
    page.evaluate("""() => {
      const original = window.fetch;
      window.uploadGate = new Promise(resolve => { window.releaseUpload = resolve; });
      window.fetch = async (...args) => {
        if (args[1]?.method === 'PUT' && String(args[0]).includes('/chunks/')) await window.uploadGate;
        return original(...args);
      };
    }""")
    for _ in range(3):
        inject(page)
    page.wait_for_function("() => window.testCapture.phase === 'pending'")
    assert page.evaluate("window.testCapture.queue.length") <= 4
    assert page.evaluate("window.testCapture.stream") is None
    page.evaluate("() => { window.releaseUpload(); }")
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    assert page.evaluate("window.testCapture.saved.state") == "interrupted"
    assert page.evaluate("window.testCapture.queue.length") == 0


def test_refresh_recovers_only_saved_prefix_and_requires_interrupted_label(page):
    start(page); inject(page)
    page.wait_for_function("() => window.testCapture.saved.chunk_count === 1")
    identifier = page.evaluate("window.testCapture.id")
    page.reload(); reopen(page, identifier)
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("未确认结束")
    playwright.expect(page.locator("#classroom-recovery-note")).to_contain_text("未保存尾部")
    page.locator("#classroom-close").click()
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("录制中断")
    record = page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}").json()
    assert record["state"] == "interrupted" and record["total_samples"] == 1600


def test_cancel_pending_microphone_releases_late_stream_without_recording(page):
    page.evaluate("""() => {
      const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia = async options => {
        const stream = await original(options); window.lateStream = stream;
        await new Promise(resolve => { window.releaseMic = resolve; }); return stream;
      };
      const Base = window.LectureClassroomCapture;
      window.LectureClassroomCapture = class extends Base {
        constructor(...args) { super(...args); window.testCapture = this; }
      };
    }""")
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    page.locator("#classroom-start").click()
    page.wait_for_function("() => !!window.releaseMic")
    page.locator("#classroom-stop").click()
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    page.evaluate("() => { window.releaseMic(); }")
    page.wait_for_function("() => window.lateStream.getTracks().every(track => track.readyState === 'ended')")
    assert page.evaluate("window.testCapture.saved.state") == "interrupted"
    assert page.evaluate("window.testCapture.saved.chunk_count") == 0


def test_short_recording_excludes_classroom_microphone_and_pagehide_releases(page):
    page.locator("#record-start").click()
    playwright.expect(page.locator("#classroom-start")).to_be_disabled()
    page.wait_for_function("() => document.getElementById('audio-clock').textContent !== '00:00'")
    page.locator("#record-stop").click()
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    start(page)
    page.evaluate("() => { window.retainedStream = window.testCapture.stream; window.dispatchEvent(new Event('pagehide')); }")
    assert page.evaluate("window.retainedStream.getTracks().every(track => track.readyState === 'ended')")
    assert page.evaluate("window.testCapture.context") is None


def test_replay_rejects_corrupt_bytes_and_delete_cascades(page):
    identifier = str(uuid4())
    page.request.post(page.url.rstrip("/") + "/api/v1/captures", data={"capture_id": identifier, "title": "Browser classroom"})
    page.request.put(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0", data=wav(), headers={"Content-Type": "audio/wav"})
    reopen(page, identifier)
    page.route(f"**/captures/{identifier}/chunks/0/audio", lambda route: route.fulfill(
        status=200, body=wav(value=456), content_type="audio/wav"))
    page.locator("#classroom-chunks button").click()
    playwright.expect(page.locator("#classroom-library-status")).to_contain_text("校验失败")
    playwright.expect(page.locator("#classroom-audio-output")).to_be_hidden()
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#classroom-delete").click()
    playwright.expect(page.locator("#classroom-library-status")).to_contain_text("已删除")
    assert page.request.get(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0/audio").status == 404


def test_context_suspend_marks_interruption_without_synthetic_gap(page):
    start(page)
    inject(page)
    page.evaluate("() => window.testCapture.context.suspend()")
    page.wait_for_function("() => window.testCapture.phase === 'done'", timeout=10000)
    assert page.evaluate("window.testCapture.saved.state") == "interrupted"
    playwright.expect(page.locator("#classroom-status")).to_contain_text("声音无法恢复")


def test_lost_close_acknowledgement_can_retry_same_seal(page):
    start(page); inject(page)
    page.wait_for_function("() => window.testCapture.saved.chunk_count === 1")
    page.evaluate("""() => {
      const original = window.fetch; let dropped = false;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (!dropped && String(args[0]).endsWith('/close')) { dropped = true; throw new TypeError('lost close acknowledgement'); }
        return response;
      };
    }""")
    page.locator("#classroom-stop").click()
    page.wait_for_function("() => window.testCapture.failed && !window.testCapture.pumping")
    assert page.evaluate("window.testCapture.queue.length") == 0
    page.locator("#classroom-retry").click()
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    assert page.evaluate("window.testCapture.saved.state") == "completed"


def test_failed_create_exposes_retry_and_exit_without_requesting_microphone(page):
    page.route("**/api/v1/captures", lambda route: route.fulfill(status=503, json={"detail": "unavailable"})
               if route.request.method == "POST" else route.continue_())
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    page.locator("#classroom-start").click()
    playwright.expect(page.locator("#classroom-retry")).to_be_enabled()
    playwright.expect(page.locator("#classroom-discard")).to_be_visible()
    page.locator("#classroom-discard").click()
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    playwright.expect(page.locator("#record-start")).to_be_enabled()


def test_pending_audio_download_survives_unavailable_storage_and_explicit_exit(page):
    start(page)
    page.route("**/chunks/*", lambda route: route.fulfill(status=503, json={"detail": "unavailable"})
               if route.request.method == "PUT" else route.continue_())
    inject(page)
    page.wait_for_function("() => window.testCapture.phase === 'pending' && window.testCapture.failed && !window.testCapture.pumping")
    with page.expect_download() as download:
        page.locator("#classroom-pending a").first.click()
    assert Path(download.value.path()).read_bytes() == wav()
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("#classroom-discard").click()
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    playwright.expect(page.locator("#classroom-pending a")).to_have_count(0)


def test_microphone_denial_seals_empty_capture_as_interrupted_and_unlocks(page):
    page.evaluate("""() => {
      navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('denied', 'NotAllowedError'); };
    }""")
    playwright.expect(page.locator("#classroom-start")).to_be_enabled()
    page.locator("#classroom-start").click()
    playwright.expect(page.locator("#classroom-status")).to_contain_text("录制已结束")
    playwright.expect(page.locator("#classroom-summary")).to_contain_text("录制中断")
    playwright.expect(page.locator("#record-start")).to_be_enabled()


def test_wrong_upload_receipt_keeps_local_pcm_for_retry(page):
    start(page)
    page.route("**/chunks/*", lambda route: route.fulfill(status=200, json={"capture_id": "wrong"})
               if route.request.method == "PUT" else route.continue_())
    inject(page)
    page.wait_for_function("() => window.testCapture.phase === 'pending' && window.testCapture.failed && !window.testCapture.pumping")
    playwright.expect(page.locator("#classroom-status")).to_contain_text("回执无效")
    assert page.evaluate("window.testCapture.queue[0].samples") == 1600
    page.unroute("**/chunks/*")
    page.locator("#classroom-retry").click()
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    assert page.evaluate("window.testCapture.saved.state") == "interrupted"


def test_classroom_mobile_long_title_and_audio_controls_do_not_overflow(page):
    identifier = str(uuid4())
    title = "A" * 120
    page.request.post(page.url.rstrip("/") + "/api/v1/captures",
                      data={"capture_id": identifier, "title": title})
    page.request.put(page.url.rstrip("/") + f"/api/v1/captures/{identifier}/chunks/0",
                     data=wav(), headers={"Content-Type": "audio/wav"})
    page.set_viewport_size({"width": 360, "height": 800})
    page.locator("#classroom-refresh").click()
    page.wait_for_function("id => !!document.querySelector(`#classroom-saved option[value='${id}']`)", arg=identifier)
    page.locator("#classroom-saved").select_option(identifier)
    page.locator("#classroom-open").click()
    playwright.expect(page.locator("#classroom-summary")).to_contain_text(title)
    page.locator("#classroom-chunks button").click()
    playwright.expect(page.locator("#classroom-audio-output")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_worklet_failure_releases_microphone_and_preserves_confirmed_prefix(page):
    start(page); inject(page)
    page.wait_for_function("() => window.testCapture.saved.chunk_count === 1")
    page.evaluate("() => { window.capturedStream = window.testCapture.stream; window.testCapture.node.dispatchEvent(new Event('processorerror')); }")
    page.wait_for_function("() => window.testCapture.phase === 'done'")
    assert page.evaluate("window.capturedStream.getTracks().every(track => track.readyState === 'ended')")
    assert page.evaluate("window.testCapture.saved.state") == "interrupted"
    assert page.evaluate("window.testCapture.saved.chunk_count") == 1
    playwright.expect(page.locator("#classroom-status")).to_contain_text("未确认缓冲可能丢失")


def prepare_whole_audio(page, state="completed", counts=(1600, 3201, 17)):
    identifier = str(uuid4()); base = page.url.rstrip("/") + "/api/v1/captures"
    assert page.request.post(base, data={"capture_id": identifier, "title": "Browser classroom"}).ok
    files = [wav(count, value=sequence * 100 - 123) for sequence, count in enumerate(counts)]
    for sequence, data in enumerate(files):
        assert page.request.put(f"{base}/{identifier}/chunks/{sequence}", data=data, headers={"Content-Type": "audio/wav"}).ok
    if state != "open":
        assert page.request.post(f"{base}/{identifier}/close", data={"expected_chunks": len(files), "state": state}).ok
    reopen(page, identifier)
    return identifier, files


@pytest.mark.parametrize('state', ['completed', 'interrupted'])
def test_whole_wav_matches_every_original_pcm_and_replays_with_matching_manifest(page, state):
    import io
    import wave
    identifier, files = prepare_whole_audio(page, state=state)
    page.locator('#classroom-whole-audio').click()
    playwright.expect(page.locator('#classroom-library-status')).to_contain_text('可连续回放')
    total = sum((len(data) - 44) // 2 for data in files)
    page.wait_for_function('expected => Math.abs(document.getElementById("classroom-player").duration - expected) < 0.001', arg=total / 16000)
    with page.expect_download() as download:
        page.locator('#classroom-audio-download').click()
    data = Path(download.value.path()).read_bytes()
    assert download.value.suggested_filename == f'classroom-{identifier}-whole.wav'
    assert data == wav(total)[:44] + b''.join(item[44:] for item in files)
    with wave.open(io.BytesIO(data), 'rb') as reader:
        assert reader.getnframes() == total and reader.getframerate() == 16000
        assert reader.getnchannels() == 1 and reader.getsampwidth() == 2
    with page.expect_download() as download:
        page.locator('#classroom-whole-manifest').click()
    manifest = json.loads(Path(download.value.path()).read_text())
    assert manifest['capture']['state'] == state
    assert manifest['output']['size_bytes'] == len(data)
    assert [x['original_wav_sha256'] for x in manifest['chunks']] == [hashlib.sha256(x).hexdigest() for x in files]
    for chunk, original in zip(manifest['chunks'], files, strict=True):
        offset = chunk['output_pcm_byte_offset']; size = chunk['output_pcm_size_bytes']
        assert data[offset:offset + size] == original[44:]
    page.locator('#classroom-chunks button').first.click()
    playwright.expect(page.locator('#classroom-audio-download')).to_have_text('下载此段 WAV')
    playwright.expect(page.locator('#classroom-whole-manifest')).to_be_disabled()


def test_whole_audio_corrupt_later_source_fails_without_exposing_prefix(page):
    identifier, files = prepare_whole_audio(page)
    corrupted = bytearray(files[1]); corrupted[-1] ^= 1
    page.route(f'**/captures/{identifier}/chunks/1/audio', lambda route: route.fulfill(body=bytes(corrupted), content_type='audio/wav'))
    later = []
    page.on('request', lambda request: later.append(request.url) if '/chunks/2/audio' in request.url else None)
    page.locator('#classroom-whole-audio').click()
    playwright.expect(page.locator('#classroom-library-status')).to_contain_text('校验失败')
    playwright.expect(page.locator('#classroom-audio-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-whole-manifest')).to_be_disabled()
    assert later == []


@pytest.mark.parametrize('leave', [False, True])
def test_whole_audio_cancel_or_pagehide_blocks_late_result_and_remaining_sources(page, leave):
    prepare_whole_audio(page)
    page.evaluate("""() => {
      const assemble = window.LectureClassroomWholeAudio.assemble;
      window.LectureClassroomWholeAudio.assemble = async (...args) => {
        try {return await assemble(...args);} finally {window.wholeSettled = true;}
      };
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (String(args[0]).includes('/chunks/0/audio')) {
          window.wholeReady = true; await new Promise(resolve => {window.releaseWhole = resolve;});
        }
        return response;
      };
    }""")
    later = []; page.on('request', lambda request: later.append(request.url) if '/chunks/1/audio' in request.url else None)
    page.locator('#classroom-whole-audio').click()
    page.wait_for_function('() => window.wholeReady === true')
    playwright.expect(page.locator('#classroom-delete')).to_be_disabled()
    playwright.expect(page.locator('#classroom-export-srt')).to_be_disabled()
    if leave:
        page.evaluate('() => window.dispatchEvent(new PageTransitionEvent("pagehide", {persisted: true}))')
    else:
        page.locator('#classroom-whole-cancel').click()
    page.evaluate('() => {window.releaseWhole();}')
    page.wait_for_function('() => window.wholeSettled === true')
    if not leave:
        playwright.expect(page.locator('#classroom-library-status')).to_contain_text('取消或超时')
        playwright.expect(page.locator('#classroom-whole-audio')).to_be_enabled()
    playwright.expect(page.locator('#classroom-whole-cancel')).to_be_hidden()
    playwright.expect(page.locator('#classroom-audio-output')).to_be_hidden()
    playwright.expect(page.locator('#classroom-whole-manifest')).to_be_disabled()
    assert later == []


@pytest.mark.parametrize('state', ['completed', 'open'])
def test_whole_audio_requires_nonempty_closed_capture(page, state):
    prepare_whole_audio(page, state=state, counts=() if state == 'completed' else (1600,))
    playwright.expect(page.locator('#classroom-whole-audio')).to_be_disabled()

"""Course hints are opt-in decoding inputs, bound to reviewed source snapshots."""
import hashlib
import json
import sys
import wave
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_asr_collect import Provider, execute, inputs  # noqa: F401
from test_courses import pack, review, saved_client  # noqa: F401
from test_transcription import result, wav_bytes
from test_warm_transcription import CountingProvider

from lecture_copilot.api.transcription import get_transcription_service
from lecture_copilot.asr.audio import ASRFailed, AudioError, inspect_audio
from lecture_copilot.asr.compare import compare
from lecture_copilot.asr.hints import build_decoding_hints
from lecture_copilot.asr.models import ASRDecodingHints, ASRHintPhrase, CourseBinding
from lecture_copilot.asr.provider import FasterWhisperProvider
from lecture_copilot.asr.service import IsolatedTranscriptionService
from lecture_copilot.asr.warm_service import WarmTranscriptionService
from lecture_copilot.asr.warm_worker import serve_worker
from lecture_copilot.context.models import CourseContextPack
from lecture_copilot.courses.models import ReviewEvent, SavedCourse
from lecture_copilot.main import app


def recipe(text="Depreciation"):
    return ASRDecodingHints(
        course=CourseBinding(course_id=uuid4(), course_version=2, course_name="Accounting",
                             content_fingerprint="a" * 64),
        phrases=[ASRHintPhrase(text=text, category="glossary", item_index=0)],
        prompt_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


def reviewed_course(client, labels):
    data = pack(client)
    original = data["glossary"][0]
    data["glossary"] = [{**original, "term": str(i)} for i in range(len(labels))]
    data["acronyms"] = []
    return SavedCourse(
        original_pack=CourseContextPack.model_validate(data), version=len(labels) + 1,
        created_at="2026-10-01T00:00:00Z", updated_at="2026-10-01T00:00:00Z",
        history=[ReviewEvent(version=i + 2, category="glossary", item_index=i, label=label,
                             value="NEVER SEND DEFINITIONS", confirmed_at="2026-10-01T00:00:00Z")
                 for i, label in enumerate(labels)],
    )


def test_reviewed_labels_only_latest_edits_provenance_and_original_pack(saved_client):  # noqa: F811
    client, _ = saved_client
    course = reviewed_course(client, [" Depreciation ", "  Capital   allowance ", "DEPRECIATION"])
    course.history.append(ReviewEvent(version=5, category="glossary", item_index=0,
        label="Amortisation", value="NEW DEFINITION", confirmed_at="2026-10-01T00:00:00Z"))
    course.version = 5
    original = course.original_pack.model_dump_json()
    hints = build_decoding_hints(course)
    assert hints.prompt == "Amortisation, Capital allowance, DEPRECIATION"
    assert [p.item_index for p in hints.phrases] == [0, 1, 2]
    assert hints.course.course_version == 5
    assert hints.course.content_fingerprint == course.original_pack.content_fingerprint
    assert "DEFINITION" not in hints.prompt
    assert course.original_pack.model_dump_json() == original
    course.history = []
    with pytest.raises(ValueError, match="confirm"):
        build_decoding_hints(course)  # Unconfirmed terms and headings do not become hints.


@pytest.mark.parametrize("labels,count,omitted", [
    ([f"Term{i}" for i in range(20)], 16, 4),
    (["A" * 120, "B" * 120, "C" * 120, "D" * 120, "Short"], 4, 1),
    (["A" * 121, "usable", "USEABLE\x00"], 1, 2),
    (["资产", "ＡＳＲ", "asr"], 2, 0),
])
def test_deterministic_selection_character_count_controls_and_unicode(saved_client, labels, count, omitted):  # noqa: F811
    client, _ = saved_client
    course = reviewed_course(client, labels)
    hints = build_decoding_hints(course)
    assert len(hints.phrases) == count and hints.omitted_count == omitted
    assert len(hints.prompt) <= 400
    assert ASRDecodingHints.model_validate_json(hints.model_dump_json()) == hints
    assert build_decoding_hints(course) == hints


@pytest.mark.parametrize("change", [
    {"prompt_sha256": "0" * 64}, {"omitted_count": -1}, {"omitted_count": True},
    {"phrases": []}, {"extra": "not allowed"},
])
def test_recipe_rejects_tampered_or_unbounded_fields(change):
    data = recipe().model_dump()
    with pytest.raises(ValidationError):
        ASRDecodingHints.model_validate({**data, **change})


class RecipeService(IsolatedTranscriptionService):
    mode = "valid"

    def _run_worker(self, directory):
        manifest = json.loads((directory / "manifest.json").read_text())
        from lecture_copilot.asr.models import AudioSource
        output = result(AudioSource.model_validate(manifest["source"]))
        output.decoding_hints = (ASRDecodingHints.model_validate(manifest["decoding_hints"])
                                 if manifest["decoding_hints"] else None)
        if self.mode == "missing":
            output.decoding_hints = None
        elif self.mode == "unexpected":
            output.decoding_hints = recipe()
        (directory / "result.json").write_text(output.model_dump_json())


def test_worker_recipe_identity_and_unprompted_default(tmp_path):
    service = RecipeService(tmp_path)
    hints = recipe()
    output = service.transcribe("audio.wav", wav_bytes(), "en", decoding_hints=hints)
    assert output.decoding_hints == hints and output.raw_text == " Original speech."
    assert output.corrected_text is None
    assert service.transcribe("audio.wav", wav_bytes(), "en").decoding_hints is None
    service.mode = "missing"
    with pytest.raises(ASRFailed):
        service.transcribe("audio.wav", wav_bytes(), "en", decoding_hints=hints)
    service.mode = "unexpected"
    with pytest.raises(ASRFailed):
        service.transcribe("audio.wav", wav_bytes(), "en")
    with pytest.raises(AudioError, match="English"):
        service.transcribe("audio.wav", wav_bytes(), "auto", decoding_hints=hints)


class HintCountingProvider(CountingProvider):
    def transcribe(self, *args, decoding_hints=None):
        output = super().transcribe(*args)
        output.decoding_hints = decoding_hints
        return output


def hint_worker(connection, model_path):
    serve_worker(connection, model_path, HintCountingProvider)


def test_warm_worker_never_carries_hints_into_next_request(tmp_path):
    service = WarmTranscriptionService(tmp_path, 10, worker_target=hint_worker)
    try:
        first, second = recipe(), recipe("Reciprocal lattice")
        outputs = [service.transcribe("audio.wav", wav_bytes(), "en", decoding_hints=h)
                   for h in (first, None, second, None)]
        assert [r.decoding_hints for r in outputs] == [first, None, second, None]
        assert (tmp_path / "loads").read_text().splitlines() == ["loaded"]
        assert all(r.raw_text == " audio.wav" and r.corrected_text is None for r in outputs)
    finally:
        service.close()


def test_native_prompt_and_alignment_retry_use_same_recipe_without_rewriting(tmp_path, monkeypatch):
    for name in ("model.bin", "config.json", "tokenizer.json"):
        (tmp_path / name).write_bytes(b"test")
    calls = []
    class Model:
        supported_languages = ("en",)
        max_length = 448
        hf_tokenizer = SimpleNamespace(encode=lambda *a, **k: SimpleNamespace(ids=[1, 2]))
        def __init__(self, *args, **kwargs):
            assert kwargs["local_files_only"]
        def transcribe(self, samples, **kwargs):
            calls.append(kwargs)
            end = 2 if len(calls) == 1 else .25
            return iter([SimpleNamespace(start=0, end=end, text=" raw original")]), SimpleNamespace(language="en")
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr("lecture_copilot.asr.provider.version", lambda _: "test")
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(16000)
        handle.writeframes(b"\0\0" * 4000)
    source, _ = inspect_audio(audio.name, audio.read_bytes())
    hints = recipe()
    provider = FasterWhisperProvider(tmp_path)
    output = provider.transcribe(audio, source, .25, "en", decoding_hints=hints)
    assert len(calls) == 2 and all(c["hotwords"] == hints.prompt for c in calls)
    assert output.decode_timing.first_pass_seconds >= 0
    assert output.decode_timing.alignment_retry_seconds is not None
    assert output.decode_timing.first_pass_seconds + output.decode_timing.alignment_retry_seconds <= output.inference_seconds
    assert output.raw_text == output.timestamp_recovery.original_raw_text == " raw original"
    assert output.decoding_hints == hints and output.corrected_text is None
    calls.clear()
    provider.transcribe(audio, source, .25, "en")
    assert all("initial_prompt" not in c for c in calls)
    assert all("hotwords" not in c for c in calls)
    with pytest.raises(AudioError):
        provider.transcribe(audio, source, .25, "auto", decoding_hints=hints)
    provider.model.hf_tokenizer = SimpleNamespace(encode=lambda *a, **k: SimpleNamespace(ids=[1] * 224))
    with pytest.raises(AudioError, match="token budget"):
        provider.transcribe(audio, source, .25, "en", decoding_hints=hints)


def test_api_requires_opt_in_confirmation_english_and_current_course(saved_client):  # noqa: F811
    client, _ = saved_client
    calls = []
    class Service:
        def transcribe(self, filename, data, language, *, decoding_hints=None):
            calls.append(decoding_hints)
            source, _ = inspect_audio(filename, data)
            output = result(source); output.decoding_hints = decoding_hints
            return output
    app.dependency_overrides[get_transcription_service] = lambda: Service()
    try:
        data = pack(client); client.post("/api/v1/courses", json=data)
        course_id = data["course_id"]
        def post(**fields):
            return client.post("/api/v1/audio/transcribe", files={"file": ("audio.wav", wav_bytes())}, data=fields)
        assert post(use_course_hints=True).status_code == 422
        assert post(use_course_hints=True, course_id=course_id, course_version=1).status_code == 422
        assert calls == []
        client.patch(f"/api/v1/courses/{course_id}/reviews", json=review())
        assert post(use_course_hints=True, course_id=course_id, course_version=1).status_code == 409
        assert post(use_course_hints=True, language="auto", course_id=course_id, course_version=2).status_code == 422
        output = post(use_course_hints=True, course_id=course_id, course_version=2)
        assert output.status_code == 200 and output.headers["cache-control"] == "no-store"
        assert output.json()["decoding_hints"]["phrases"][0]["text"] == "Depreciation"
        assert output.json()["raw_text"] == " Original speech."
        assert output.json()["decoding_hints"]["course"] == output.json()["course"]
        baseline = post(course_id=course_id, course_version=2)
        assert baseline.status_code == 200 and baseline.json()["decoding_hints"] is None
        assert calls[-1] is None and len(calls) == 2
    finally:
        app.dependency_overrides.pop(get_transcription_service)


class HintCollectionProvider(Provider):
    def transcribe(self, *args, decoding_hints=None):
        output = super().transcribe(*args)
        output.decoding_hints = decoding_hints
        return output


def test_paired_collection_pins_hints_preserves_baseline_and_resume(inputs, tmp_path):  # noqa: F811
    hints = recipe()
    execute(inputs, HintCollectionProvider())
    hinted_plan = inputs[4].model_copy(update={"run_id": "hinted", "decoding_hints": hints})
    hinted_inputs = (*inputs[:3], tmp_path / "hinted", hinted_plan)
    execute(hinted_inputs, HintCollectionProvider())
    resumed = HintCollectionProvider(); execute(hinted_inputs, resumed)
    assert resumed.calls == []
    with pytest.raises(ValueError, match="settings changed"):
        execute((*hinted_inputs[:4], hinted_plan.model_copy(update={"decoding_hints": recipe("Different")})), HintCollectionProvider())
    report = compare(*inputs[:3], [inputs[3], hinted_inputs[3]], tmp_path / "comparison")
    assert len(report["common_sample_ids"]) == 3
    assert report["collection_evidence"][0]["plan"]["decoding_hints"] is None
    assert report["collection_evidence"][1]["plan"]["decoding_hints"] == hints.model_dump(mode="json")
    evidence = [json.loads(line) for line in (hinted_inputs[3] / "evidence.jsonl").read_text().splitlines()]
    assert all(r["result"]["decoding_hints"] == hints.model_dump(mode="json") for r in evidence[1:])


def test_collection_rejects_provider_ignoring_requested_hints(inputs):  # noqa: F811
    plan = inputs[4].model_copy(update={"decoding_hints": recipe()})
    class Ignoring(HintCollectionProvider):
        def transcribe(self, *args, **kwargs):
            return super().transcribe(*args)
    runs = execute((*inputs[:4], plan), Ignoring())
    assert all(p.status == "failed" and p.raw_text is None for p in runs.runs[0].predictions)

import json
from uuid import uuid4

import pytest
from test_course_links import record_and_request
from test_sessions import client as session_client
from test_sessions import request

from lecture_copilot.courses.models import ReviewRequest
from lecture_copilot.notes.course_links import link_course
from lecture_copilot.notes.service import ExtractiveNotesService
from lecture_copilot.sessions.importing import MAX_IMPORT_BYTES, ImportTooLarge, parse_import
from lecture_copilot.sessions.models import SaveSession, SessionBundle

client = session_client


def upload(api, data, target=None, omit=False):
    return api.post(
        "/api/v1/sessions/import",
        files={"file": ("backup.json", data, "application/json")},
        data={"session_id": str(target or uuid4()), "omit_course_links": str(omit).lower()},
    )


def test_roundtrip_new_copy_safe_retry_and_restore_deleted_backup(client):
    api, repo, _ = client
    original = repo.save(request())
    data = original.model_dump_json(indent=2).encode()
    target = uuid4()
    imported = upload(api, data, target)
    assert imported.status_code == 200 and imported.headers["cache-control"] == "no-store"
    result = imported.json()
    assert result["session_id"] == str(target) and result["version"] == 1
    assert result["bundle"] == original.bundle.model_dump(mode="json")
    assert result["title"] == original.title
    assert upload(api, data, target).json() == result
    assert repo.list("", 50, 0).total == 2
    repo.change(original.session_id, 1)
    restored = upload(api, data)
    assert restored.status_code == 200 and restored.json()["session_id"] != str(original.session_id)
    assert restored.json()["bundle"] == result["bundle"]
    assert upload(api, data, original.session_id).status_code == 422


@pytest.mark.parametrize(
    "kind",
    [
        "malformed",
        "empty",
        "encoding",
        "duplicate",
        "unknown",
        "nested_unknown",
        "invented",
        "wrong_translation",
        "nan",
        "deep",
        "chronology",
        "naive",
        "schema",
    ],
)
def test_untrusted_files_fail_without_writing_or_echoing(client, kind):
    api, repo, _ = client
    saved = repo.save(request())
    value = saved.model_dump(mode="json")
    if kind == "unknown":
        value["PRIVATE_UNSUPPORTED"] = "private content"
    if kind == "nested_unknown":
        value["bundle"]["source_transcript"]["invented_summary"] = "PRIVATE secret"
    if kind == "invented":
        value["bundle"]["notes"]["highlights"][0]["text"] = "PRIVATE secret"
    if kind == "wrong_translation":
        value["bundle"]["translation"]["source_text"] = "PRIVATE secret"
    if kind == "chronology":
        value["updated_at"] = "2000-01-01T00:00:00Z"
    if kind == "naive":
        value["created_at"] = "2000-01-01T00:00:00"
    if kind == "schema":
        value["bundle"]["schema_version"] = "99"
    data = json.dumps(value).encode()
    if kind == "malformed":
        data = b"{PRIVATE"
    if kind == "empty":
        data = b""
    if kind == "encoding":
        data = b"\xffPRIVATE"
    if kind == "duplicate":
        data = data[:-1] + b',"title":"PRIVATE replacement"}'
    if kind == "nan":
        data = data[:-1] + b',"PRIVATE":NaN}'
    if kind == "deep":
        data = b"[" * 2000 + b"]" * 2000
    response = upload(api, data)
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store" and "PRIVATE" not in response.text
    assert repo.list("", 50, 0).total == 1


def test_linked_import_requires_current_evidence_or_explicit_removal(client):
    api, repo, courses = client
    record, nr = record_and_request()
    courses.save(record.original_pack)
    courses.review(
        record.original_pack.course_id,
        ReviewRequest(
            expected_version=1,
            category="glossary",
            item_index=0,
            label="Depreciation",
            value="reviewed allocation",
        ),
    )
    notes = ExtractiveNotesService().extract(nr)
    notes.course_links = link_course(notes, record)
    saved = repo.save(
        SaveSession(
            session_id=uuid4(),
            title="Historical evidence",
            bundle=SessionBundle(source_transcript=nr.transcript, notes=notes),
        )
    )
    data = saved.model_dump_json().encode()
    target = uuid4()
    assert upload(api, data, target).status_code == 200
    forged = saved.model_dump(mode="json")
    forged["bundle"]["notes"]["course_links"]["segments"][0]["matches"][0]["value"] = (
        "PRIVATE fabricated"
    )
    assert upload(api, json.dumps(forged).encode()).status_code == 422
    courses.review(
        record.original_pack.course_id,
        ReviewRequest(
            expected_version=2,
            category="glossary",
            item_index=0,
            label="New term",
            value="New value",
        ),
    )
    assert upload(api, data).status_code == 409
    assert upload(api, data, target).status_code == 200  # An already committed retry stays valid.
    plain = upload(api, data, omit=True)
    assert plain.status_code == 200
    expected = saved.bundle.model_dump(mode="json")
    expected["notes"]["course_links"] = None
    assert plain.json()["bundle"] == expected
    assert repo.load(saved.session_id).bundle.notes.course_links is not None


def test_bom_limits_identifier_and_retired_target(client):
    api, repo, _ = client
    saved = repo.save(request())
    data = saved.model_dump_json().encode()
    assert upload(api, b"\xef\xbb\xbf" + data).status_code == 200
    with pytest.raises(ImportTooLarge):
        parse_import(b" " * (MAX_IMPORT_BYTES + 1), uuid4())
    response = upload(api, b" " * (MAX_IMPORT_BYTES + 1))
    assert response.status_code == 413 and response.headers["cache-control"] == "no-store"
    target = uuid4()
    assert upload(api, data, target).status_code == 200
    repo.change(target, 1)
    assert upload(api, data, target).status_code == 409


def test_historical_decoding_hints_survive_storage_export_and_strict_import(client):
    from test_asr_hints import recipe

    from lecture_copilot.asr.models import TranscriptionResult
    api, repository, _ = client
    entry = request()
    hints = recipe()
    entry.bundle.source_transcript.decoding_hints = hints
    entry.bundle.source_transcript.course = hints.course
    from lecture_copilot.notes.models import NotesRequest

    entry.bundle.notes = ExtractiveNotesService().extract(NotesRequest(transcript=entry.bundle.source_transcript))
    stored = repository.save(entry)
    imported = upload(api, stored.model_dump_json().encode(), omit=True)
    assert imported.status_code == 200
    assert imported.json()["bundle"]["source_transcript"]["decoding_hints"] == hints.model_dump(mode="json")
    # Older results that omitted the new field remain readable.
    old = entry.bundle.source_transcript.model_dump()
    old.pop("decoding_hints")
    assert TranscriptionResult.model_validate(old).decoding_hints is None
    forged = stored.model_dump(mode="json")
    forged["bundle"]["source_transcript"]["decoding_hints"]["prompt_sha256"] = "0" * 64
    assert upload(api, json.dumps(forged).encode()).status_code == 422
    mismatch = entry.bundle.source_transcript.model_dump()
    mismatch["course"]["course_version"] += 1
    with pytest.raises(ValueError, match="different course"):
        TranscriptionResult.model_validate(mismatch)

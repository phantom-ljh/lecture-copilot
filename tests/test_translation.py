import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.main import app
from lecture_copilot.translation.models import (
    MAX_RESULT_BYTES,
    TranslationFailed,
    TranslationRequest,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
    text_hash,
)
from lecture_copilot.translation.provider import MarianTranslationProvider, split_source
from lecture_copilot.translation.service import IsolatedTranslationService


def result_data(text="Depreciation is an expense."):
    return {
        "source_text": text,
        "source_sha256": text_hash(text),
        "translated_text": "折旧是一项费用。",
        "chunks": [{"source_text": text, "translated_text": "折旧是一项费用。"}],
        "engine_version": "fixture",
        "model_sha256": "a" * 64,
        "tokenizer_sha256": "b" * 64,
        "inference_seconds": 0.1,
    }


@pytest.mark.parametrize("text", ["", " \n\t", "a" * 6001, "\x00asset", "\ud800"])
def test_request_rejects_invalid_text(text):
    with pytest.raises(ValidationError):
        TranslationRequest(text=text)


@pytest.mark.parametrize(
    "change",
    [
        {"source_sha256": "c" * 64},
        {"translated_text": "different"},
        {"chunks": [{"source_text": "different", "translated_text": "折旧"}]},
        {"chunks": [{"source_text": "Depreciation is an expense.", "translated_text": ""}]},
        {"inference_seconds": float("nan")},
        {"target_language": "zh-Hant"},
    ],
)
def test_result_rejects_inconsistent_or_invalid_output(change):
    with pytest.raises(ValidationError):
        TranslationResult.model_validate({**result_data(), **change})


@pytest.mark.parametrize(
    "text",
    [
        "Sentence one.\n  Sentence two? " * 150,
        "unbroken" * 700,
        "Multiple\tspaces  and\r\nlines. " * 180,
        "你好🙂" * 1800,
    ],
)
def test_chunking_preserves_exact_source_and_bounds(text):
    parts = split_source(text, lambda part: list(part))
    assert "".join(parts) == text
    assert len(parts) <= 64
    assert all(0 < len(part) <= 180 for part in parts)


def test_extreme_tokenization_is_rejected_without_truncation():
    with pytest.raises(TranslationFailed):
        split_source("ab", lambda part: ["token"] * 181)


def test_provider_prefix_budgets_and_rejects_incomplete_decode():
    calls = []
    provider = object.__new__(MarianTranslationProvider)
    provider.source = SimpleNamespace(encode=lambda text, out_type: [text])
    provider.target = SimpleNamespace(decode=lambda tokens: "译文" if tokens else "")
    provider.engine_version = "test"
    provider.model_sha256 = "a" * 64
    provider.tokenizer_sha256 = "b" * 64

    def translate(tokens, **options):
        calls.append((tokens, options))
        return [SimpleNamespace(hypotheses=[["译文", "</s>"]])]

    provider.translator = SimpleNamespace(translate_batch=translate)
    text = " An asset.\nRevenue. "
    assert provider.translate(text).source_text == text
    tokens, options = calls[0]
    assert tokens == [[">>cmn_Hans<<", text, "</s>"]]
    assert options["max_input_length"] == 0 and options["return_end_token"]
    provider.translator.translate_batch = lambda *a, **k: [
        SimpleNamespace(hypotheses=[["unfinished"]])
    ]
    with pytest.raises(TranslationFailed):
        provider.translate(text)


@pytest.mark.parametrize(
    "failure", ["malformed", "mismatch", "oversize", "missing", "timeout", "crash", "unavailable"]
)
def test_service_failure_cleanup_and_identity(tmp_path, monkeypatch, failure):
    monkeypatch.setattr("lecture_copilot.translation.service.translation_available", lambda _: True)
    service = IsolatedTranslationService(tmp_path)
    directories = []

    def worker(directory):
        directories.append(directory)
        if failure == "timeout":
            raise subprocess.TimeoutExpired("worker", 60)
        if failure == "crash":
            raise subprocess.CalledProcessError(1, "worker")
        if failure == "missing":
            return
        payload = {
            "malformed": "{",
            "oversize": "a" * (MAX_RESULT_BYTES + 1),
            "mismatch": json.dumps(result_data("another source")),
            "unavailable": '{"error":"unavailable"}',
        }[failure]
        (directory / "result.json").write_text(payload)

    monkeypatch.setattr(service, "_run_worker", worker)
    expected = {"timeout": TranslationTimeout, "unavailable": TranslationUnavailable}.get(
        failure, TranslationFailed
    )
    with pytest.raises(expected):
        service.translate("Depreciation is an expense.")
    assert directories and all(not directory.exists() for directory in directories)


def test_service_success_and_missing_model(tmp_path, monkeypatch):
    service = IsolatedTranslationService(None)
    with pytest.raises(TranslationUnavailable):
        service.translate("asset")
    monkeypatch.setattr("lecture_copilot.translation.service.translation_available", lambda _: True)
    service = IsolatedTranslationService(tmp_path)
    directories = []

    def worker(directory):
        directories.append(directory)
        manifest = json.loads((directory / "manifest.json").read_text())
        (directory / "result.json").write_text(json.dumps(result_data(manifest["text"])))

    monkeypatch.setattr(service, "_run_worker", worker)
    assert service.translate("asset").source_text == "asset"
    assert all(not directory.exists() for directory in directories)


def test_api_contract_validation_private_errors_and_no_source_relabeling():
    with TestClient(app) as client:
        app.dependency_overrides[get_translation_service] = lambda: SimpleNamespace(
            translate=lambda text: TranslationResult.model_validate(result_data(text))
        )
        try:
            response = client.post("/api/v1/translation/translate", json={"text": " asset "})
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.json()["source_text"] == " asset "
            for payload in [
                {"text": "asset", "source_language": "zh"},
                {"text": "asset", "course_id": "unverified"},
                {"text": " "},
            ]:
                assert client.post("/api/v1/translation/translate", json=payload).status_code == 422
            surrogate = client.post(
                "/api/v1/translation/translate",
                content=b'{"text":"\\ud800"}',
                headers={"Content-Type": "application/json"},
            )
            assert surrogate.status_code == 422
            assert "input" not in surrogate.json()["detail"][0]
            invalid = client.post("/api/v1/translation/translate", json={"text": " "})
            assert invalid.headers["cache-control"] == "no-store"
            for error, status in [
                (TranslationFailed(), 502),
                (TranslationTimeout(), 504),
                (TranslationUnavailable(), 503),
            ]:

                def failed(text, failure=error):
                    raise failure

                app.dependency_overrides[get_translation_service] = lambda: SimpleNamespace(
                    translate=failed
                )
                response = client.post("/api/v1/translation/translate", json={"text": "asset"})
                assert response.status_code == status
                assert "no-store" in response.headers["cache-control"]
            app.dependency_overrides[get_translation_service] = lambda: SimpleNamespace(
                translate=lambda text: TranslationResult.model_validate(result_data("wrong"))
            )
            assert (
                client.post("/api/v1/translation/translate", json={"text": "asset"}).status_code
                == 502
            )
        finally:
            app.dependency_overrides.clear()


@pytest.mark.skipif(not os.environ.get("RUN_TRANSLATION_MODEL_TESTS"), reason="local model opt-in")
def test_real_offline_translation():
    model = Path(os.environ["TRANSLATION_TEST_MODEL_PATH"])
    result = IsolatedTranslationService(model).translate(
        "Depreciation is the allocation of the cost of an asset over its useful life. "
        "Revenue minus expenses equals profit."
    )
    assert "折旧" in result.translated_text
    assert "利润" in result.translated_text
    assert result.source_sha256 == text_hash(result.source_text)

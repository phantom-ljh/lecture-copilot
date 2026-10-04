import json
import subprocess
import sys
import urllib.error

import pytest
from fastapi.testclient import TestClient

from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.config import settings
from lecture_copilot.main import app
from lecture_copilot.translation import deepseek_worker
from lecture_copilot.translation.deepseek import DeepSeekTranslationProvider
from lecture_copilot.translation.models import (
    TranslationFailed,
    TranslationResult,
    TranslationTimeout,
    TranslationUnavailable,
    text_hash,
)
from lecture_copilot.translation.remote import (
    DeepSeekTranslationService,
    deepseek_translation_available,
)
from lecture_copilot.translation.service import IsolatedTranslationService


def deepseek_result(text="asset", translated="资产"):
    return {
        "source_text": text,
        "source_sha256": text_hash(text),
        "translated_text": translated,
        "chunks": [{"source_text": text, "translated_text": translated}],
        "engine": "deepseek-api",
        "engine_version": "deepseek-api",
        "model_name": "deepseek-chat",
        "model_sha256": None,
        "tokenizer_sha256": None,
        "inference_seconds": 0.01,
    }


def test_remote_and_local_fingerprint_contracts_are_enforced():
    result = TranslationResult.model_validate(deepseek_result())
    assert result.model_sha256 is None and result.tokenizer_sha256 is None
    with pytest.raises(ValueError, match="local translation requires"):
        TranslationResult.model_validate(
            {**deepseek_result(), "engine": "ctranslate2-marian", "model_name": "opus-mt-en-zh"}
        )
    with pytest.raises(ValueError, match="remote translation does not use"):
        TranslationResult.model_validate({**deepseek_result(), "model_sha256": "a" * 64})


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self.payload


def test_deepseek_provider_posts_exact_source_and_parses_translation(monkeypatch):
    captured = {}

    def urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse(
            json.dumps({"choices": [{"message": {"content": "资产"}}]}).encode("utf-8")
        )

    monkeypatch.setattr(
        "lecture_copilot.translation.deepseek.urllib.request.urlopen", urlopen
    )
    provider = DeepSeekTranslationProvider(
        "secret-key", base_url="https://example.test/api", model="deepseek-chat", timeout_seconds=17
    )
    result = provider.translate("asset")

    assert result.source_text == "asset"
    assert result.translated_text == "资产"
    assert result.engine == "deepseek-api"
    assert result.model_name == "deepseek-chat"
    assert result.model_sha256 is None and result.tokenizer_sha256 is None
    assert "".join(chunk.source_text for chunk in result.chunks) == "asset"

    request = captured["request"]
    assert request.full_url == "https://example.test/api/chat/completions"
    assert request.get_header("Authorization") == "Bearer secret-key"
    assert captured["timeout"] == 17
    payload = json.loads(request.data.decode("utf-8"))
    assert payload["model"] == "deepseek-chat"
    assert payload["messages"][1] == {"role": "user", "content": "asset"}


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("http", TranslationFailed),
        ("malformed", TranslationFailed),
        ("empty", TranslationFailed),
        ("timeout", TranslationTimeout),
    ],
)
def test_deepseek_provider_maps_failures_without_echoing_private_input(
    monkeypatch, failure, expected
):
    def urlopen(request, timeout):
        if failure == "http":
            raise urllib.error.HTTPError(request.full_url, 500, "boom", {}, None)
        if failure == "timeout":
            raise TimeoutError()
        if failure == "empty":
            return FakeResponse(b'{"choices": [{"message": {"content": "  "}}]}')
        return FakeResponse(b"{not json")

    monkeypatch.setattr(
        "lecture_copilot.translation.deepseek.urllib.request.urlopen", urlopen
    )
    provider = DeepSeekTranslationProvider("secret-key")
    with pytest.raises(expected):
        provider.translate("private source text")


def test_deepseek_service_runs_worker_isolated_and_preserves_source(tmp_path, monkeypatch):
    service = DeepSeekTranslationService(
        "secret-key", "https://example.test", "deepseek-chat", timeout_seconds=60
    )
    directories = []

    def worker(directory):
        directories.append(directory)
        manifest = json.loads((directory / "manifest.json").read_text())
        (directory / "result.json").write_text(
            json.dumps(deepseek_result(manifest["text"])), encoding="utf-8"
        )

    monkeypatch.setattr(service, "_run_worker", worker)
    result = service.translate("asset")
    assert result.source_text == "asset" and result.engine == "deepseek-api"
    assert directories and all(not directory.exists() for directory in directories)


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("unavailable", TranslationUnavailable),
        ("timeout-worker", TranslationTimeout),
        ("subprocess-timeout", TranslationTimeout),
        ("malformed", TranslationFailed),
        ("mismatch", TranslationFailed),
    ],
)
def test_deepseek_service_maps_failures_and_cleans_up(monkeypatch, failure, expected):
    service = DeepSeekTranslationService(
        "secret-key", "https://example.test", "deepseek-chat", timeout_seconds=60
    )
    directories = []

    def worker(directory):
        directories.append(directory)
        if failure == "subprocess-timeout":
            raise subprocess.TimeoutExpired("worker", 60)
        payload = {
            "unavailable": {"error": "unavailable"},
            "timeout-worker": {"error": "timeout"},
            "malformed": {"bad": "shape"},
            "mismatch": deepseek_result("different"),
        }[failure]
        (directory / "result.json").write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(service, "_run_worker", worker)
    with pytest.raises(expected):
        service.translate("asset")
    assert directories and all(not directory.exists() for directory in directories)


def test_deepseek_service_without_key_is_unavailable():
    with pytest.raises(TranslationUnavailable):
        DeepSeekTranslationService(None, "https://example.test", "deepseek-chat").translate(
            "asset"
        )


def test_service_selection_is_explicit_and_defaults_to_local(monkeypatch):
    monkeypatch.setattr(settings, "translation_engine", "local")
    assert isinstance(get_translation_service(), IsolatedTranslationService)

    monkeypatch.setattr(settings, "translation_engine", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", "secret-key")
    assert isinstance(get_translation_service(), DeepSeekTranslationService)


def test_deepseek_availability_requires_explicit_key_and_model(monkeypatch):
    monkeypatch.setattr(settings, "translation_engine", "local")
    monkeypatch.setattr(settings, "deepseek_api_key", "secret-key")
    assert deepseek_translation_available() is False
    monkeypatch.setattr(settings, "translation_engine", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", None)
    assert deepseek_translation_available() is False
    monkeypatch.setattr(settings, "deepseek_api_key", "secret-key")
    monkeypatch.setattr(settings, "deepseek_model", "deepseek-chat")
    assert deepseek_translation_available() is True


def test_ui_config_marks_deepseek_available_without_new_keys(monkeypatch):
    monkeypatch.setattr(settings, "translation_engine", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", "secret-key")
    monkeypatch.setattr(settings, "deepseek_base_url", "https://example.test")
    monkeypatch.setattr(settings, "deepseek_model", "deepseek-chat")
    with TestClient(app) as client:
        config = client.get("/ui/config").json()
    assert config["translation_available"] is True
    assert "deepseek_api_key" not in config


def test_deepseek_worker_writes_validated_result_without_manifest_key(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_COPILOT_DEEPSEEK_API_KEY", "secret-key")
    directory = tmp_path / "worker"
    directory.mkdir()
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "text": "asset",
                "base_url": "https://example.test",
                "model": "deepseek-chat",
                "timeout_seconds": 60,
            }
        ),
        encoding="utf-8",
    )

    captured = {}

    class FakeProvider:
        def __init__(self, api_key, base_url, model, timeout_seconds):
            captured.update(
                api_key=api_key,
                base_url=base_url,
                model=model,
                timeout_seconds=timeout_seconds,
            )

        def translate(self, text):
            return TranslationResult.model_validate(deepseek_result(text))

    monkeypatch.setattr(deepseek_worker, "DeepSeekTranslationProvider", FakeProvider)
    monkeypatch.setattr(sys, "argv", ["deepseek_worker", str(directory)])
    deepseek_worker.main()

    assert captured["api_key"] == "secret-key"
    assert captured["base_url"] == "https://example.test"
    result = json.loads((directory / "result.json").read_text())
    assert result["source_text"] == "asset" and result["engine"] == "deepseek-api"


@pytest.mark.parametrize("mode,expected", [
    ("missing-key", "unavailable"),
    ("timeout", "timeout"),
    ("failed", "failed"),
])
def test_deepseek_worker_maps_errors_to_generic_labels(tmp_path, monkeypatch, mode, expected):
    if mode != "missing-key":
        monkeypatch.setenv("LECTURE_COPILOT_DEEPSEEK_API_KEY", "secret-key")
    directory = tmp_path / "worker"
    directory.mkdir()
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "text": "asset",
                "base_url": "https://example.test",
                "model": "deepseek-chat",
                "timeout_seconds": 60,
            }
        ),
        encoding="utf-8",
    )

    class FakeProvider:
        def __init__(self, *args, **kwargs):
            pass

        def translate(self, text):
            if mode == "timeout":
                raise TranslationTimeout()
            raise RuntimeError("private detail")

    monkeypatch.setattr(deepseek_worker, "DeepSeekTranslationProvider", FakeProvider)
    monkeypatch.setattr(sys, "argv", ["deepseek_worker", str(directory)])
    deepseek_worker.main()
    assert json.loads((directory / "result.json").read_text()) == {"error": expected}

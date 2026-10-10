import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from lecture_copilot.config import Settings, settings
from lecture_copilot.main import app
from lecture_copilot.network import COOKIE, SESSION_SECONDS, signature

TOKEN = "a1" * 32
ORIGIN = "https://classroom.example"


@pytest.fixture
def network(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "network_origin", ORIGIN)
    monkeypatch.setattr(settings, "network_access_token", SecretStr(TOKEN))
    monkeypatch.setattr(settings, "course_database_path", tmp_path / "courses.sqlite3")
    monkeypatch.setattr(settings, "session_database_path", tmp_path / "sessions.sqlite3")
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client:
        yield client


def login(client):
    return client.post("/network/login", data={"token": TOKEN}, headers={"Origin": ORIGIN})


@pytest.mark.parametrize("values", [
    {"network_origin": ORIGIN}, {"network_access_token": TOKEN},
    {"network_origin": "http://classroom.example", "network_access_token": TOKEN},
    {"network_origin": ORIGIN + "/", "network_access_token": TOKEN},
    {"network_origin": "https://user:pass@classroom.example", "network_access_token": TOKEN},
    {"network_origin": "https://classroom.example:bad", "network_access_token": TOKEN},
    {"network_origin": ORIGIN, "network_access_token": "short"},
])
def test_invalid_network_configuration(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


def test_configuration_keeps_secret_out_of_repr():
    config = Settings(_env_file=None, network_origin=ORIGIN, network_access_token=TOKEN)
    assert TOKEN not in repr(config)


def test_unauthenticated_routes_and_assets_are_private(network):
    assert network.get("/").headers["location"] == "/network/login"
    for path in ["/ui/config", "/ui/setup", "/api/v1/courses", "/assets/index.html", "/docs",
                 f"/api/v1/captures/{uuid4()}/progress"]:
        response = network.get(path)
        assert response.status_code == 401
        assert response.headers["cache-control"] == "no-store"
    page = network.get("/network/login")
    assert page.status_code == 200 and "无需在电脑上安装模型" in page.text
    assert TOKEN not in page.text


def test_login_cookie_and_audio_roundtrip_without_client_models(network, monkeypatch):
    response = login(network)
    assert response.status_code == 303
    cookie = response.headers["set-cookie"]
    for flag in ["HttpOnly", "Secure", "SameSite=strict", "Path=/", "Max-Age=43200"]:
        assert flag in cookie
    assert TOKEN not in cookie
    assert network.get("/").status_code == 200
    config = network.get("/ui/config").json()
    assert config["network_mode"] is True
    assert TOKEN not in str(config) and ORIGIN not in str(config)
    capture = str(uuid4())
    headers = {"Origin": ORIGIN}
    assert network.post("/api/v1/captures", json={"capture_id": capture, "title": "Network"},
                        headers=headers).status_code == 200
    from test_capture import wav
    audio = wav(1600)
    path = f"/api/v1/captures/{capture}/chunks/0"
    assert network.put(path, content=audio, headers={**headers, "Content-Type": "audio/wav"}).status_code == 200
    assert network.get(path + "/audio").content == audio
    assert network.post(f"/api/v1/captures/{capture}/close",
                        json={"expected_chunks": 1, "state": "completed"},
                        headers=headers).status_code == 200
    # Synthetic providers exercise the real durable ASR/translation API and cache;
    # this is a network contract test, not an accuracy/latency benchmark.
    from test_capture_transcripts import FakeASR
    from test_capture_translations import FakeTranslator

    from lecture_copilot.api.transcription import get_transcription_service
    from lecture_copilot.api.translation import get_translation_service

    asr, translation = FakeASR(), FakeTranslator()
    monkeypatch.setitem(app.dependency_overrides, get_transcription_service, lambda: asr)
    monkeypatch.setitem(app.dependency_overrides, get_translation_service, lambda: translation)
    raw = network.post(path + "/transcript", json={"language": "en"}, headers=headers)
    assert raw.status_code == 200
    payload = {"language": "en", "source_transcript_sha256": raw.json()["result_sha256"]}
    translated = network.post(path + "/translation", json=payload, headers=headers)
    assert translated.status_code == 200
    assert translated.json()["result"]["source_text"] == raw.json()["result"]["raw_text"]
    assert network.post(path + "/translation", json=payload, headers=headers).json() == translated.json()
    assert len(asr.calls) == len(translation.calls) == 1
    progress = network.get(f"/api/v1/captures/{capture}/progress?include_translation=true")
    assert progress.status_code == 200
    assert progress.json()["transcripts"]["completed"][0]["result_sha256"] == raw.json()["result_sha256"]
    assert progress.json()["translations"]["entries"][0]["translation_sha256"] == translated.json()["translation_sha256"]


@pytest.mark.parametrize("origin", [None, "https://other.example", "null"])
def test_cross_origin_and_missing_origin_mutations_rejected(network, origin):
    login(network)
    headers = {} if origin is None else {"Origin": origin}
    assert network.post("/api/v1/captures", json={}, headers=headers).status_code == 403
    assert network.post("/network/login", data={"token": TOKEN}, headers=headers).status_code == 403


def test_duplicate_origin_wrong_host_and_login_failures(network):
    assert network.get("/", headers={"Host": "other.example"}).status_code == 403
    assert network.post("/network/login", data={"token": TOKEN},
                        headers=[("Origin", ORIGIN), ("Origin", ORIGIN)]).status_code == 403
    for body in ["token=wrong", "token=" + "x" * 1100, "token=" + TOKEN + "&token=" + TOKEN]:
        assert network.post("/network/login", content=body,
                            headers={"Origin": ORIGIN, "Content-Type": "application/x-www-form-urlencoded"}).status_code == 401


@pytest.mark.parametrize("kind", ["expired", "future", "tampered", "malformed"])
def test_invalid_session_cookie(network, kind):
    expires = str(int(time.time()) + (-1 if kind == "expired" else SESSION_SECONDS + 5 if kind == "future" else 60))
    value = expires + "." + signature(expires, TOKEN)
    if kind == "tampered":
        value = expires + "." + "f" * 64
    if kind == "malformed":
        value = "bad"
    network.cookies.set(COOKIE, value)
    assert network.get("/ui/config").status_code == 401


def test_logout_and_token_rotation(network, monkeypatch):
    login(network)
    assert network.post("/network/logout", headers={"Origin": ORIGIN}).status_code == 303
    assert network.get("/ui/config").status_code == 401
    login(network)
    monkeypatch.setattr(settings, "network_access_token", SecretStr("b2" * 32))
    assert network.get("/ui/config").status_code == 401


def test_launcher_requires_explicit_network_configuration(tmp_path, monkeypatch, capsys):
    from lecture_copilot.launcher import main
    monkeypatch.chdir(tmp_path)
    assert main(["--network", "--check-only"]) == 2
    assert main(["--host", "0.0.0.0", "--check-only"]) == 2
    monkeypatch.setenv("LECTURE_COPILOT_NETWORK_ORIGIN", ORIGIN)
    monkeypatch.setenv("LECTURE_COPILOT_NETWORK_ACCESS_TOKEN", TOKEN)
    assert main(["--check-only"]) == 2
    assert main(["--network", "--check-only"]) == 0
    assert TOKEN not in capsys.readouterr().out

from fastapi.testclient import TestClient

from lecture_copilot.config import settings
from lecture_copilot.main import app


def test_workspace_assets_security_and_current_config(monkeypatch) -> None:
    monkeypatch.setattr(settings, "parse_max_files", 2)
    monkeypatch.setattr(settings, "parse_max_upload_mb", 7)
    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert 'lang="zh-CN"' in response.text
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/assets/workspace.css").status_code == 200
        assert client.get("/assets/workspace.js").status_code == 200
        assert client.get("/assets/recorder.js").status_code == 200
        assert client.get("/assets/transcript-view.js").status_code == 200
        assert client.get("/assets/transcript-timeline.js").status_code == 200
        assert client.get("/assets/translation.js").status_code == 200
        assert client.get("/assets/translation-client.js").status_code == 200
        assert client.get("/assets/notes.js").status_code == 200
        assert client.get("/assets/sessions.js").status_code == 200
        assert client.get("/assets/session-audio-client.js").status_code == 200
        assert client.get("/assets/notes-client.js").status_code == 200
        assert client.get("/assets/live-translation.js").status_code == 200
        assert client.get("/assets/live-captions.js").status_code == 200
        assert client.get("/assets/pcm-window.js").status_code == 200
        assert client.get("/assets/pcm-capture.js").status_code == 200
        for asset in ("classroom.js", "classroom-capture.js", "classroom-worklet.js", "classroom-transcripts.js", "classroom-transcript-client.js", "classroom-subtitles.js", "classroom-whole-audio.js", "classroom-live-review.js", "classroom-live-review-client.js"):
            assert client.get(f"/assets/{asset}").status_code == 200
        assert "media-src 'self' blob:" in response.headers["content-security-policy"]
        assert "microphone=(self)" in response.headers["permissions-policy"]
        config = client.get("/ui/config").json()
        assert config["max_files"] == 2
        assert config["max_file_bytes"] == 7 * 1024 * 1024
        assert config["parse_url"] == f"{settings.api_prefix}/ingestion/parse"
        assert config["notes_url"] == f"{settings.api_prefix}/notes/extract"
        assert set(config) == {
            "network_mode",
            "caption_progress_available",
            "preview_available", "preview_delta_available", "preview_busy_recovery_available",
            "preview_url",
            "summary_available",
            "summary_timeout_seconds",
            "notes_url",
            "sessions_url",
            "captures_url",
            "translate_url",
            "translation_available",
            "translation_timeout_seconds",
            "transcribe_url",
            "asr_available",
            "asr_timeout_seconds",
            "parse_url",
            "context_url",
            "courses_url",
            "max_files",
            "max_file_bytes",
            "parse_timeout_seconds",
        }

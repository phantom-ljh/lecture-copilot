import tomllib
from pathlib import Path

from fastapi.testclient import TestClient

from lecture_copilot.main import app

client = TestClient(app)


def test_health_endpoint() -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "Lecture Copilot"
    release_version = tomllib.loads(Path('pyproject.toml').read_text())['project']['version']
    assert body["version"] == app.version == release_version

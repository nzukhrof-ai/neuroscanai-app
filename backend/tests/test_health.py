import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app


def test_health_returns_ok(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_cors_allows_only_frontend_origin(settings: Settings) -> None:
    client = TestClient(create_app(settings))

    allowed = client.get("/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    blocked = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in blocked.headers


def test_settings_refuse_to_load_without_database_url(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_api_docs_hidden_in_production(settings: Settings) -> None:
    prod = settings.model_copy(update={"app_env": "production"})
    client = TestClient(create_app(prod))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404

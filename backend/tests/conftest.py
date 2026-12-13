"""Shared test setup. Tests use dummy settings and never read your real .env."""

import pytest

from app.core.config import Settings

TEST_ENV = {
    "APP_ENV": "test",
    "FRONTEND_ORIGIN": "http://localhost:3000",
    "DATABASE_URL": "postgresql+psycopg://test:test@localhost:5432/test",
    "REDIS_URL": "redis://localhost:6379/0",
}


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)

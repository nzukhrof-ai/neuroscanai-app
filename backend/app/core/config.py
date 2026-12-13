"""Application settings, read from environment variables and the repo-root .env file.

The app refuses to start if a required value is missing or has the wrong type.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, PostgresDsn, RedisDsn
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/core/config.py -> repo root is three folders up.
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        # .env also holds values for docker-compose and the frontend; ignore those here.
        extra="ignore",
        frozen=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    frontend_origin: AnyHttpUrl
    database_url: PostgresDsn
    redis_url: RedisDsn
    smtp_host: str = Field(default="localhost", min_length=1)
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    mail_from: str = Field(default="no-reply@neuroscan.local", min_length=3)

    @property
    def cors_origin(self) -> str:
        """The frontend origin exactly as browsers send it (no trailing slash)."""
        return str(self.frontend_origin).rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment / .env

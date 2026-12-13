"""Shared test setup.

- `settings`: dummy settings that never read your real .env (for tests without a database).
- `db`: a session on a real PostgreSQL test database. Each test runs in a transaction that is
  rolled back afterwards, so tests never see each other's data.

The test database is TEST_DATABASE_URL if set, otherwise DATABASE_URL with "_test" added to the
database name (neuroscan -> neuroscan_test). It is created if missing and rebuilt from the
migrations once per test run. As a safety rule, its name must end in "_test".
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import make_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]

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


# ---------------------------------------------------------------- database


def _test_database_url() -> URL:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        url = make_url(explicit)
    else:
        # Reads DATABASE_URL from the environment or .env, without printing it.
        base = make_url(str(Settings().database_url))
        url = base.set(database=f"{base.database}_test")
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(
            f"Refusing to use database {url.database!r} for tests: its name must end in '_test'."
        )
    return url


def _create_database_if_missing(url: URL) -> None:
    admin = make_engine(url.set(database="postgres").render_as_string(hide_password=False))
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        exists = conn.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": url.database}
        )
        if not exists:
            # The name was checked above (ends in _test, comes from our own settings).
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()


def _alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    # ConfigParser treats % as special; escape it in passwords.
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    url = _test_database_url()
    _create_database_if_missing(url)
    url_str = url.render_as_string(hide_password=False)

    # Start from an empty schema, then build it with the real migrations.
    engine = make_engine(url_str)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    command.upgrade(_alembic_config(url_str), "head")
    return url_str


@pytest.fixture(scope="session")
def alembic_config(database_url: str) -> Config:
    return _alembic_config(database_url)


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    eng = make_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    """A session whose work is always rolled back at the end of the test."""
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()

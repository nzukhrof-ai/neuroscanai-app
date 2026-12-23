"""Shared test setup.

- `settings`: dummy settings that never read your real .env (for tests without a database).
- `db`: a session on a real PostgreSQL test database. Each test runs in a transaction that is
  rolled back afterwards, so tests never see each other's data.

The test database is TEST_DATABASE_URL if set, otherwise DATABASE_URL with "_test" added to the
database name (neuroscan -> neuroscan_test). It is created if missing and rebuilt from the
migrations once per test run. As a safety rule, its name must end in "_test".

- `redis`: Redis from TEST_REDIS_URL, otherwise REDIS_URL. Each test writes only under its own
  random key prefix and deletes exactly those keys afterwards; other keys are never touched.
- `api`: a test client for the whole app, wired to `db`, `redis`, a fake mailbox (`outbox`) and
  a sleep function that records waits instead of waiting (`sleeps`).
- Tests marked `real_llm` call the real local model (Ollama). They are skipped unless
  RUN_REAL_LLM=1 is set, so CI and the normal run never need Ollama; there a fake client is used.
"""

import base64
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis import Redis
from sqlalchemy import Engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.cookies import CSRF_HEADER
from app.api.deps import Sleep, get_mailer, get_redis, get_sleep
from app.core.config import REPO_ROOT, Settings
from app.core.mailer import OutgoingEmail
from app.core.rate_limit import RedisContext
from app.db.session import get_db, make_engine
from app.main import create_app

BACKEND_DIR = Path(__file__).resolve().parents[1]

TEST_ENV = {
    "APP_ENV": "test",
    "FRONTEND_ORIGIN": "http://localhost:3000",
    "DATABASE_URL": "postgresql+psycopg://test:test@localhost:5432/test",
    "REDIS_URL": "redis://localhost:6379/0",
    "SESSION_SECRET": "test-only-session-secret-0123456789-abcdefghij",
    # Bytes 0x00..0x1f: a fixed, obviously fake key for tests only. Built in code so no
    # key-shaped string sits in the source (gitleaks would rightly flag one).
    "MASTER_KEY": base64.urlsafe_b64encode(bytes(range(32))).decode("ascii"),
}


class _ConnectionSettings(BaseSettings):
    """Only the two addresses the tests need from .env; the rest of .env is not required."""

    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    database_url: str
    redis_url: str


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if os.environ.get("RUN_REAL_LLM") == "1":
        return
    skip = pytest.mark.skip(reason="calls the real local LLM; set RUN_REAL_LLM=1 to run it")
    for item in items:
        if "real_llm" in item.keywords:
            item.add_marker(skip)


# ---------------------------------------------------------------- database


def _test_database_url() -> URL:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        url = make_url(explicit)
    else:
        # Reads DATABASE_URL from the environment or .env, without printing it.
        base = make_url(_ConnectionSettings().database_url)
        url = base.set(database=f"{base.database}_test")
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(
            f"Refusing to use database {url.database!r} for tests: its name must end in '_test'."
        )
    return url


def _create_database_if_missing(url: URL) -> None:
    admin = make_engine(url.set(database="postgres").render_as_string(hide_password=False))
    try:
        conn_cm = admin.connect()
    except OperationalError:
        # Stop the whole run with one clear line instead of an error per test.
        pytest.exit(
            f"PostgreSQL does not answer at {url.host}:{url.port}. Start it: docker compose up -d",
            returncode=3,
        )
    with conn_cm.execution_options(isolation_level="AUTOCOMMIT") as conn:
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


@pytest.fixture
def committed(engine: Engine) -> Iterator[Engine]:
    """For tests with several connections at once, which must really commit. Empties the tables they
    wrote to afterwards (of the test database only, see above), the audit log included: other
    tests count its entries. Its triggers refuse that, so they are off for this one transaction."""
    yield engine
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        conn.execute(text("TRUNCATE users, audit_log CASCADE"))
        conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


# ---------------------------------------------------------------- redis


@pytest.fixture(scope="session")
def redis_client() -> Iterator[Redis]:
    url = os.environ.get("TEST_REDIS_URL") or _ConnectionSettings().redis_url
    client = Redis.from_url(url, decode_responses=True, socket_timeout=5)
    client.ping()
    yield client
    client.close()


@pytest.fixture
def redis(redis_client: Redis) -> Iterator[RedisContext]:
    ctx = RedisContext(redis_client, prefix=f"test:{uuid.uuid4().hex}:")
    yield ctx
    keys = list(redis_client.scan_iter(match=f"{ctx.prefix}*"))
    if keys:
        redis_client.delete(*keys)


# ---------------------------------------------------------------- api


class Outbox:
    """Collects emails instead of sending them."""

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    def send(self, email: OutgoingEmail) -> None:
        self.sent.append(email)

    def kinds(self) -> list[str]:
        return [email.kind for email in self.sent]


class SleepRecorder:
    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


@pytest.fixture
def outbox() -> Outbox:
    return Outbox()


@pytest.fixture
def sleeps() -> SleepRecorder:
    return SleepRecorder()


ApiFactory = Callable[..., TestClient]


@pytest.fixture
def make_api(
    settings: Settings,
    db: Session,
    redis: RedisContext,
    outbox: Outbox,
    sleeps: SleepRecorder,
) -> ApiFactory:
    """Build a client; pass settings changes (e.g. trusted_proxies) or a client address."""

    def build(
        *,
        peer: tuple[str, int] = ("testclient", 50000),
        redis_ctx: RedisContext | None = None,
        csrf: bool = True,
        **changes: object,
    ) -> TestClient:
        """csrf=True: the client fetches a CSRF token first and sends it on every request,
        as the frontend will. The base URL is https because the cookies are Secure."""
        app: FastAPI = create_app(settings.model_copy(update=changes))
        sleep: Sleep = sleeps
        chosen_redis = redis_ctx or redis
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_redis] = lambda: chosen_redis
        app.dependency_overrides[get_mailer] = lambda: outbox
        app.dependency_overrides[get_sleep] = lambda: sleep
        client = TestClient(app, base_url="https://testserver", client=peer)
        if csrf:
            client.headers[CSRF_HEADER] = client.get("/auth/csrf").json()["csrf_token"]
        return client

    return build


@pytest.fixture
def api(make_api: ApiFactory) -> TestClient:
    return make_api()

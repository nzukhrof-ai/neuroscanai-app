"""Database engine and sessions.

Built lazily (on first use, not on import), so importing the app never needs a database.
"""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def make_engine(url: str) -> Engine:
    return create_engine(
        url,
        pool_pre_ping=True,
        # An error message in a log names the statement, never the values in it (D254).
        hide_parameters=True,
        # The session time zone is UTC, so timestamps read back as UTC. A database that does not
        # answer fails after 10 s instead of hanging the request, the worker or the tests.
        connect_args={"options": "-c timezone=UTC", "connect_timeout": 10},
    )


@lru_cache
def get_engine() -> Engine:
    return make_engine(str(get_settings().database_url))


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request, closed afterwards."""
    with get_sessionmaker()() as session:
        yield session

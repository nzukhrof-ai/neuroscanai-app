"""The migrations build exactly the schema the models describe, and can be undone and redone."""

import warnings

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

import app.models  # noqa: F401  (registers every table)
from app.db.base import Base


def _schema_differences(engine: Engine) -> list[object]:
    with engine.connect() as conn, warnings.catch_warnings():
        # Alembic cannot compare expression indexes such as lower(email) and says so with a
        # warning; that index is checked directly in test_users_email_index_is_on_lower_email.
        warnings.filterwarnings("ignore", message=".*expression.*", category=UserWarning)
        warnings.filterwarnings("ignore", message=".*functional.*", category=UserWarning)
        return list(compare_metadata(MigrationContext.configure(conn), Base.metadata))


def test_models_match_migrations(engine: Engine) -> None:
    assert _schema_differences(engine) == []


def test_users_email_index_is_on_lower_email(engine: Engine) -> None:
    indexes = {ix["name"]: ix for ix in inspect(engine).get_indexes("users")}
    index = indexes["uq_users_email_lower"]
    assert index["unique"] is True
    assert "lower" in str(index.get("expressions", ""))


def test_downgrade_to_empty_and_upgrade_again(alembic_config: Config, engine: Engine) -> None:
    command.downgrade(alembic_config, "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}

    command.upgrade(alembic_config, "head")
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "refresh_tokens",
        "email_tokens",
        "audit_log",
        "recovery_codes",
        "external_identities",
        "scans",
        "stored_files",
        "analyses",
    } <= tables
    assert _schema_differences(engine) == []

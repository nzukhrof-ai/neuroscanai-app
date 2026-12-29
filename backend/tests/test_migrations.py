"""The migrations build exactly the schema the models describe, and can be undone and redone."""

import uuid
import warnings

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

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
        "reports",
        "patient_details",
        "report_edits",
        "report_approvals",
        "report_approval_warnings",
        "profile_photos",
        "trusted_devices",
    } <= tables
    assert _schema_differences(engine) == []


def test_heads_and_history_can_be_listed(alembic_config: Config) -> None:
    """They import every migration outside a running one, where op.f() does not work (D225)."""
    command.heads(alembic_config)
    command.history(alembic_config)


def test_the_checks_on_stored_files_keep_their_names(
    alembic_config: Config, engine: Engine
) -> None:
    def names() -> set[str | None]:
        return {check["name"] for check in inspect(engine).get_check_constraints("stored_files")}

    wanted = {"ck_stored_files_file_kind", "ck_stored_files_sequence_matches_kind"}
    try:
        for revision in ("0006", "0005"):
            command.downgrade(alembic_config, revision)
            assert wanted <= names()
        command.upgrade(alembic_config, "0006")
        assert wanted <= names()
    finally:
        command.upgrade(alembic_config, "head")
    assert wanted <= names()


def test_existing_images_get_the_default_sequence(alembic_config: Config, engine: Engine) -> None:
    """Migration 0004 on a database that already holds files: images are labelled, masks not."""
    command.downgrade(alembic_config, "0003")
    user_id, scan_id = uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, role, consented_at) "
                    "VALUES (:id, 'old@example.com', :role, now())"
                ),
                {"id": user_id, "role": "clinician"},
            )
            conn.execute(
                text(
                    "INSERT INTO scans (id, owner_id, status, upload_format, upload_bytes) "
                    "VALUES (:id, :owner, 'queued', 'nifti', 1)"
                ),
                {"id": scan_id, "owner": user_id},
            )
            for kind in ("image", "mask", "quarantine"):
                conn.execute(
                    text(
                        "INSERT INTO stored_files "
                        "(id, owner_id, scan_id, kind, wrapped_key, plaintext_bytes) "
                        "VALUES (:id, :owner, :scan, :kind, 'k', 1)"
                    ),
                    {"id": uuid.uuid4(), "owner": user_id, "scan": scan_id, "kind": kind},
                )
        command.upgrade(alembic_config, "head")
        with engine.connect() as conn:
            rows = conn.execute(
                text("SELECT kind, sequence FROM stored_files WHERE scan_id = :scan"),
                {"scan": scan_id},
            ).all()
        assert {tuple(row) for row in rows} == {
            ("image", "t1c"),
            ("mask", None),
            ("quarantine", None),
        }
    finally:
        command.upgrade(alembic_config, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


def test_reports_can_be_undone_when_some_are_stored(alembic_config: Config, engine: Engine) -> None:
    """Migration 0006 down: the stored kind "report" is removed with the table, other files stay."""
    user_id, scan_id = uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, role, consented_at) "
                    "VALUES (:id, 'report@example.com', :role, now())"
                ),
                {"id": user_id, "role": "clinician"},
            )
            conn.execute(
                text(
                    "INSERT INTO scans (id, owner_id, status, upload_format, upload_bytes) "
                    "VALUES (:id, :owner, 'queued', 'nifti', 1)"
                ),
                {"id": scan_id, "owner": user_id},
            )
            for kind in ("mask", "report"):
                conn.execute(
                    text(
                        "INSERT INTO stored_files "
                        "(id, owner_id, scan_id, kind, wrapped_key, plaintext_bytes) "
                        "VALUES (:id, :owner, :scan, :kind, 'k', 1)"
                    ),
                    {"id": uuid.uuid4(), "owner": user_id, "scan": scan_id, "kind": kind},
                )
        command.downgrade(alembic_config, "0005")
        with engine.connect() as conn:
            kinds = conn.scalars(
                text("SELECT kind FROM stored_files WHERE scan_id = :scan"), {"scan": scan_id}
            ).all()
        assert kinds == ["mask"]
    finally:
        command.upgrade(alembic_config, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})


def test_a_waiting_choice_of_series_can_be_undone(alembic_config: Config, engine: Engine) -> None:
    """Migration 0015 down: a study waiting for the choice stops, and its raw files go with their
    keys; the T1C of a study that waits for its T2 stays."""
    user_id, choosing, waiting = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, role, consented_at) "
                    "VALUES (:id, 'series@example.com', 'clinician', now())"
                ),
                {"id": user_id},
            )
            for scan_id, status in ((choosing, "choosing_series"), (waiting, "awaiting_files")):
                conn.execute(
                    text(
                        "INSERT INTO scans (id, owner_id, status, upload_format, upload_bytes, "
                        "study_3d) VALUES (:id, :owner, :status, 'dicom_zip', 1, true)"
                    ),
                    {"id": scan_id, "owner": user_id, "status": status},
                )
            for scan_id, kind, sequence, number in (
                (choosing, "quarantine", None, 1),
                (choosing, "quarantine", None, 2),
                (choosing, "quarantine", "t2", None),
                (choosing, "series_list", None, None),
                (waiting, "quarantine", "t1c", None),
            ):
                conn.execute(
                    text(
                        "INSERT INTO stored_files (id, owner_id, scan_id, kind, sequence, "
                        "series_number, wrapped_key, plaintext_bytes) "
                        "VALUES (:id, :owner, :scan, :kind, :sequence, :number, 'k', 1)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "owner": user_id,
                        "scan": scan_id,
                        "kind": kind,
                        "sequence": sequence,
                        "number": number,
                    },
                )
        command.downgrade(alembic_config, "0014")
        with engine.connect() as conn:
            owner = {"owner": user_id}
            files = conn.scalars(
                text("SELECT scan_id FROM stored_files WHERE owner_id = :owner"), owner
            ).all()
            states = conn.execute(
                text("SELECT id, status, error_code FROM scans WHERE owner_id = :owner"), owner
            ).all()
        assert files == [waiting]
        assert {tuple(row) for row in states} == {
            (choosing, "failed", "interrupted"),
            (waiting, "awaiting_files", None),
        }
    finally:
        command.upgrade(alembic_config, "head")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})

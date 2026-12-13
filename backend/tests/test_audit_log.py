"""Audit log: hash chain, append-only in the database, tamper detection, no secrets."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.services.audit import (
    GENESIS_HASH,
    AuditDetailsError,
    AuditEvent,
    record_event,
    verify_chain,
)


def test_entries_are_chained(db: Session) -> None:
    first = record_event(db, AuditEvent.REGISTERED, details={"role": "clinician"})
    second = record_event(db, AuditEvent.LOGIN_SUCCEEDED, actor_user_id=uuid.uuid4())
    assert first.prev_hash == GENESIS_HASH
    assert second.prev_hash == first.entry_hash
    assert first.entry_hash != second.entry_hash
    assert len(second.entry_hash) == 32


def test_untouched_chain_verifies(db: Session) -> None:
    for _ in range(5):
        record_event(db, AuditEvent.LOGIN_FAILED, details={"reason": "bad_password"})
    db.expire_all()  # read everything back from the database before checking
    result = verify_chain(db)
    assert result.ok is True
    assert result.entries_checked == 5


def test_entry_timestamps_are_utc(db: Session) -> None:
    entry = record_event(db, AuditEvent.LOGGED_OUT)
    db.expire_all()
    stored = db.get(AuditLog, entry.id)
    assert stored is not None
    assert stored.occurred_at.utcoffset() is not None
    assert stored.occurred_at.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET event_type = 'auth.changed'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ],
)
def test_database_refuses_changes(db: Session, statement: str) -> None:
    record_event(db, AuditEvent.REGISTERED)
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text(statement))
    db.rollback()


def test_tampering_is_detected(db: Session) -> None:
    record_event(db, AuditEvent.LOGIN_SUCCEEDED, details={"method": "password"})
    target = record_event(db, AuditEvent.ACCOUNT_LOCKED, details={"failures": 10})
    record_event(db, AuditEvent.LOGIN_SUCCEEDED, details={"method": "password"})

    # Simulate someone with direct database access editing an old entry.
    # (The trigger is switched off inside this test's transaction only; the rollback restores it.)
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
    db.execute(
        text("UPDATE audit_log SET details = '{\"failures\": 1}' WHERE id = :id"),
        {"id": target.id},
    )
    db.expire_all()

    result = verify_chain(db)
    assert result.ok is False
    assert result.first_broken_id == target.id
    assert result.entries_checked == 1


def test_removing_an_entry_from_the_middle_is_detected(db: Session) -> None:
    record_event(db, AuditEvent.REGISTERED)
    middle = record_event(db, AuditEvent.EMAIL_VERIFIED)
    after = record_event(db, AuditEvent.LOGIN_SUCCEEDED)

    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_update_delete"))
    db.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": middle.id})
    db.expire_all()

    result = verify_chain(db)
    assert result.ok is False
    assert result.first_broken_id == after.id


@pytest.mark.parametrize(
    "details",
    [
        {"password": "hunter2hunter2"},
        {"reset_token": "abc"},
        {"Refresh_Token_Hash": "abc"},
        {"api_key": "abc"},
        {"client_secret": "abc"},
        {"session_cookie": "abc"},
    ],
)
def test_secret_looking_details_are_refused(db: Session, details: dict[str, str]) -> None:
    with pytest.raises(AuditDetailsError):
        record_event(db, AuditEvent.LOGIN_FAILED, details=details)  # type: ignore[arg-type]


def test_nested_details_are_refused(db: Session) -> None:
    with pytest.raises(AuditDetailsError):
        record_event(db, AuditEvent.LOGIN_FAILED, details={"nested": {"a": 1}})  # type: ignore[dict-item]

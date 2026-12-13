"""User table rules: lowercase unique emails, random UUIDs, UTC timestamps."""

import uuid
from datetime import UTC, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.time import utcnow
from app.models import User, UserRole


def make_user(email: str = "clinician@example.com") -> User:
    return User(email=email, password_hash="not-a-real-hash", consented_at=utcnow())


def test_normalize_email_trims_and_lowercases() -> None:
    assert normalize_email("  Dr.Ali@Example.COM ") == "dr.ali@example.com"


def test_model_stores_email_normalized(db: Session) -> None:
    user = make_user("  Ayesha.Tariq@Example.COM ")
    db.add(user)
    db.flush()
    assert user.email == "ayesha.tariq@example.com"


def test_same_email_in_different_case_is_rejected(db: Session) -> None:
    db.add(make_user("sana@example.com"))
    db.flush()
    db.add(make_user("SANA@Example.com"))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_database_rejects_uppercase_email_even_without_the_model(db: Session) -> None:
    # Raw SQL skips the model's normalisation; the check constraint must still refuse it.
    with pytest.raises(IntegrityError, match="ck_users_email_lowercase"):
        db.execute(
            text(
                "INSERT INTO users (id, email, password_hash, role, consented_at) "
                "VALUES (:id, :email, 'x', 'clinician', now())"
            ),
            {"id": uuid.uuid4(), "email": "Upper@Example.com"},
        )
    db.rollback()


def test_database_rejects_unknown_role(db: Session) -> None:
    with pytest.raises(IntegrityError):
        db.execute(
            text(
                "INSERT INTO users (id, email, password_hash, role, consented_at) "
                "VALUES (:id, 'role@example.com', 'x', 'superuser', now())"
            ),
            {"id": uuid.uuid4()},
        )
    db.rollback()


def test_user_ids_are_random_uuid4(db: Session) -> None:
    first, second = make_user("a@example.com"), make_user("b@example.com")
    db.add_all([first, second])
    db.flush()
    assert first.id.version == 4
    assert first.id != second.id


def test_new_user_defaults(db: Session) -> None:
    user = make_user()
    db.add(user)
    db.flush()
    assert user.role is UserRole.CLINICIAN
    assert user.failed_login_count == 0
    assert user.is_email_verified is False


def test_utcnow_is_timezone_aware_utc() -> None:
    now = utcnow()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_timestamps_read_back_as_utc(db: Session) -> None:
    user = make_user()
    db.add(user)
    db.flush()
    db.expire_all()  # force a fresh read from the database
    stored = db.get(User, user.id)
    assert stored is not None
    for value in (stored.created_at, stored.updated_at, stored.password_changed_at):
        assert value.tzinfo is not None
        assert value.utcoffset() == timedelta(0)
    assert abs(stored.created_at - utcnow()) < timedelta(minutes=1)
    assert stored.consented_at.astimezone(UTC) == stored.consented_at


def test_database_session_time_zone_is_utc(db: Session) -> None:
    assert db.scalar(text("SHOW timezone")) == "UTC"

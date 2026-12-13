"""Database rules added in M2: authenticator-app columns, recovery codes, Google links."""

import hashlib

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models import ExternalIdentity, IdentityProvider, RecoveryCode, User, UserRole


def make_user(email: str = "clinician@example.com", **fields: object) -> User:
    values: dict[str, object] = {
        "email": email,
        "password_hash": "not-a-real-hash",
        "consented_at": utcnow(),
    }
    values.update(fields)
    return User(**values)


def test_account_without_password_is_allowed(db: Session) -> None:
    user = make_user(password_hash=None)
    db.add(user)
    db.flush()
    assert user.password_hash is None


def test_admin_without_authenticator_app_is_refused(db: Session) -> None:
    db.add(make_user(role=UserRole.ADMIN))
    with pytest.raises(IntegrityError, match="ck_users_admin_has_totp"):
        db.flush()
    db.rollback()


def test_admin_with_authenticator_app_is_allowed(db: Session) -> None:
    user = make_user(role=UserRole.ADMIN, totp_secret_enc=b"x" * 45, totp_enabled_at=utcnow())
    db.add(user)
    db.flush()
    assert user.has_totp


def test_admin_cannot_turn_the_app_off(db: Session) -> None:
    user = make_user(role=UserRole.ADMIN, totp_secret_enc=b"x" * 45, totp_enabled_at=utcnow())
    db.add(user)
    db.flush()
    user.totp_enabled_at = None
    with pytest.raises(IntegrityError, match="ck_users_admin_has_totp"):
        db.flush()
    db.rollback()


def test_enabled_app_needs_a_secret(db: Session) -> None:
    db.add(make_user(totp_enabled_at=utcnow()))
    with pytest.raises(IntegrityError, match="ck_users_totp_enabled_has_secret"):
        db.flush()
    db.rollback()


def test_recovery_code_hashes_are_unique(db: Session) -> None:
    user = make_user()
    db.add(user)
    db.flush()
    code_hash = hashlib.sha256(b"AAAA-BBBB-CCCC-DDDD").digest()
    db.add(RecoveryCode(user_id=user.id, code_hash=code_hash))
    db.flush()
    db.add(RecoveryCode(user_id=user.id, code_hash=code_hash))
    with pytest.raises(IntegrityError, match="uq_recovery_codes_code_hash"):
        db.flush()
    db.rollback()


def _identity(user: User, subject: str) -> ExternalIdentity:
    return ExternalIdentity(
        user_id=user.id, provider=IdentityProvider.GOOGLE, subject=subject, email=user.email
    )


def test_one_google_account_links_to_one_user_only(db: Session) -> None:
    first, second = make_user("a@example.com"), make_user("b@example.com")
    db.add_all([first, second])
    db.flush()
    db.add(_identity(first, "google-sub-1"))
    db.flush()
    db.add(_identity(second, "google-sub-1"))
    with pytest.raises(IntegrityError, match="uq_external_identities_provider_subject"):
        db.flush()
    db.rollback()


def test_a_user_has_at_most_one_google_account(db: Session) -> None:
    user = make_user()
    db.add(user)
    db.flush()
    db.add(_identity(user, "google-sub-1"))
    db.flush()
    db.add(_identity(user, "google-sub-2"))
    with pytest.raises(IntegrityError, match="uq_external_identities_user_id_provider"):
        db.flush()
    db.rollback()


def test_deleting_a_user_deletes_codes_and_links(db: Session) -> None:
    user = make_user()
    db.add(user)
    db.flush()
    db.add(RecoveryCode(user_id=user.id, code_hash=hashlib.sha256(b"code").digest()))
    db.add(_identity(user, "google-sub-1"))
    db.flush()
    db.delete(user)
    db.flush()
    db.expire_all()
    assert db.scalars(select(RecoveryCode)).all() == []
    assert db.scalars(select(ExternalIdentity)).all() == []

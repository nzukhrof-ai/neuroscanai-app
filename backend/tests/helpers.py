"""Small helpers shared by the API tests. Synthetic data only."""

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import totp
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.mailer import OutgoingEmail
from app.core.passwords import hash_password
from app.core.time import utcnow
from app.models import AuditLog, User, UserRole
from app.services.two_factor import secret_context

PASSWORD = "quiet lantern orbit shelf"


def add_user(
    db: Session,
    email: str = "clinician@example.com",
    *,
    password: str = PASSWORD,
    verified: bool = True,
    role: UserRole = UserRole.CLINICIAN,
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password),
        role=role,
        consented_at=utcnow(),
        email_verified_at=utcnow() if verified else None,
    )
    db.add(user)
    db.commit()
    return user


def turn_on_2fa(db: Session, settings: Settings, user: User) -> str:
    """The authenticator app is on; returns its secret, for making codes."""
    secret = totp.new_secret()
    cipher = FieldCipher(settings.master_key_bytes)
    user.totp_secret_enc = cipher.encrypt(secret.encode("ascii"), context=secret_context(user.id))
    user.totp_enabled_at = utcnow()
    db.commit()
    return secret


def token_from(email: OutgoingEmail) -> str:
    match = re.search(r"/verify-email#token=([A-Za-z0-9_-]+)", email.body)
    assert match, "no verification link in the email"
    return match.group(1)


def audit_events(db: Session) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))


def register_body(email: str = "new.clinician@example.com", **changes: object) -> dict[str, object]:
    body: dict[str, object] = {
        "email": email,
        "password": PASSWORD,
        "role": "clinician",
        "consent": True,
    }
    body.update(changes)
    return body

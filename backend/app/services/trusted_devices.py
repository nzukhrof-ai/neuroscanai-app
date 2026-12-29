"""Remember this device for 30 days: skips the two-factor code, never the password or Google (D252).

The cookie holds "<random>.<HMAC of random>"; the database only the SHA-256 of the random part. The
30 days are fixed, not renewed by use. All devices are forgotten when the password changes, when
two-factor is turned off or reset, when the account is locked, on "Sign out of all devices", and on
request in Settings. Who may use one is decided in services/two_factor.py.

Nothing here commits, except `forget_on_request`.
"""

import hashlib
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.core.tokens import new_device_token, read_device_token
from app.models import TrustedDevice
from app.services.audit import AuditEvent, record_event

DEVICE_TTL = timedelta(days=30)


def _hash(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("ascii")).digest()


def remember(db: Session, *, user_id: uuid.UUID, secret: str, ip: str) -> str:
    """Store a new device; returns the value for the cookie."""
    now = utcnow()
    db.execute(
        delete(TrustedDevice).where(
            TrustedDevice.user_id == user_id, TrustedDevice.expires_at <= now
        )
    )
    raw, cookie = new_device_token(secret=secret)
    db.add(
        TrustedDevice(
            user_id=user_id, token_hash=_hash(raw), created_at=now, expires_at=now + DEVICE_TTL
        )
    )
    record_event(db, AuditEvent.DEVICE_REMEMBERED, actor_user_id=user_id, details={"ip": ip})
    return cookie


def is_remembered(db: Session, *, user_id: uuid.UUID, cookie: str | None, secret: str) -> bool:
    raw = read_device_token(cookie, secret=secret)
    if raw is None:
        return False
    return bool(
        db.scalar(
            select(
                select(TrustedDevice.id)
                .where(
                    TrustedDevice.token_hash == _hash(raw),
                    TrustedDevice.user_id == user_id,
                    TrustedDevice.expires_at > utcnow(),
                )
                .exists()
            )
        )
    )


def count(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(TrustedDevice)
            .where(TrustedDevice.user_id == user_id, TrustedDevice.expires_at > utcnow())
        )
        or 0
    )


def forget_all(db: Session, user_id: uuid.UUID) -> int:
    rows = db.scalars(
        delete(TrustedDevice).where(TrustedDevice.user_id == user_id).returning(TrustedDevice.id)
    )
    return len(rows.all())


def forget_on_request(db: Session, *, user_id: uuid.UUID, ip: str) -> None:
    forgotten = forget_all(db, user_id)
    record_event(
        db,
        AuditEvent.DEVICES_FORGOTTEN,
        actor_user_id=user_id,
        details={"devices": forgotten, "ip": ip},
    )
    db.commit()

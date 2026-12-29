"""Login sessions: refresh tokens that rotate, with reuse detection (SECURITY.md section 4).

A login starts a session (a "family" of refresh tokens). Each refresh marks the presented token used
and issues a new one in the same family. If a token that was already used is presented again,
someone has a copy of it (theft), so the whole family is revoked: both the thief and the real user
are signed out, and the user signs in again. The access token names its family, and every request
checks that the family is still active, so logout takes effect at once.

Refresh tokens are 256-bit random, stored only as SHA-256, valid 7 days from their issue, but never
past 30 days from the login that started the session (absolute maximum age): after that the user
signs in again, however active they were.

A session also ends without activity (D251). The page signs out after 30 minutes without mouse,
keyboard or touch, and reports real activity here at most once a minute. IDLE_LIMIT is the server's
own limit for when the page cannot do it (closed laptop, copied cookies): a little longer, so the
page always comes first. Other requests, such as asking again whether an analysis is done, do not
count as activity.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import exists, func, select, update
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.core.tokens import create_access_token
from app.models import RefreshToken, User
from app.services import trusted_devices
from app.services.audit import AuditEvent, record_event

REFRESH_TOKEN_TTL = timedelta(days=7)
MAX_SESSION_AGE = timedelta(days=30)
IDLE_LIMIT = timedelta(minutes=32)
_USER_AGENT_MAX = 255


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    refresh_token: str
    session_id: uuid.UUID
    refresh_expires_at: datetime


def _hash(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("ascii", errors="replace")).digest()


def _issue(
    db: Session,
    *,
    user_id: uuid.UUID,
    family_id: uuid.UUID,
    user_agent: str | None,
    secret: str,
    now: datetime,
    session_started: datetime,
    last_active: datetime,
) -> IssuedTokens:
    raw = secrets.token_urlsafe(32)
    expires_at = min(now + REFRESH_TOKEN_TTL, session_started + MAX_SESSION_AGE)
    db.add(
        RefreshToken(
            user_id=user_id,
            family_id=family_id,
            token_hash=_hash(raw),
            created_at=now,
            expires_at=expires_at,
            last_active_at=last_active,
            user_agent=(user_agent or None) and user_agent[:_USER_AGENT_MAX],
        )
    )
    db.flush()
    access = create_access_token(user_id=user_id, session_id=family_id, secret=secret, now=now)
    return IssuedTokens(
        access_token=access, refresh_token=raw, session_id=family_id, refresh_expires_at=expires_at
    )


def session_started_at(db: Session, session_id: uuid.UUID) -> datetime | None:
    """When the login that started this session happened (its first refresh token)."""
    return db.scalar(
        select(func.min(RefreshToken.created_at)).where(RefreshToken.family_id == session_id)
    )


def start_session(
    db: Session, *, user_id: uuid.UUID, user_agent: str | None, secret: str
) -> IssuedTokens:
    now = utcnow()
    issued = _issue(
        db,
        user_id=user_id,
        family_id=uuid.uuid4(),
        user_agent=user_agent,
        secret=secret,
        now=now,
        session_started=now,
        last_active=now,
    )
    db.commit()
    return issued


def _find(db: Session, raw: str) -> RefreshToken | None:
    token_hash = _hash(raw)
    row = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )
    if row is None or not hmac.compare_digest(row.token_hash, token_hash):
        return None
    return row


def _revoke_family(db: Session, family_id: uuid.UUID, now: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def rotate(
    db: Session, *, raw: str, user_agent: str | None, ip: str, secret: str
) -> IssuedTokens | None:
    """Swap a refresh token for a new pair. None if it is unknown, expired, revoked or reused."""
    row = _find(db, raw)
    now = utcnow()
    if row is None or row.revoked_at is not None:
        db.rollback()
        return None
    if row.used_at is not None:
        # Presented a second time: a copy exists somewhere. End the whole session.
        _revoke_family(db, row.family_id, now)
        record_event(
            db,
            AuditEvent.REFRESH_TOKEN_REUSED,
            actor_user_id=row.user_id,
            details={"session": str(row.family_id), "ip": ip},
        )
        db.commit()
        return None
    if row.last_active_at <= now - IDLE_LIMIT:
        _revoke_family(db, row.family_id, now)
        record_event(
            db,
            AuditEvent.LOGGED_OUT,
            actor_user_id=row.user_id,
            details={"session": str(row.family_id), "ip": ip, "reason": "no_activity"},
        )
        db.commit()
        return None
    started = session_started_at(db, row.family_id)
    if row.expires_at <= now or started is None or started + MAX_SESSION_AGE <= now:
        db.rollback()
        return None
    user = db.get(User, row.user_id)
    if user is None or not user.is_email_verified:
        db.rollback()
        return None

    row.used_at = now
    issued = _issue(
        db,
        user_id=row.user_id,
        family_id=row.family_id,
        user_agent=user_agent,
        secret=secret,
        now=now,
        session_started=started,
        last_active=row.last_active_at,  # renewing the session is not activity
    )
    db.commit()
    return issued


def session_active(db: Session, *, user_id: uuid.UUID, session_id: uuid.UUID) -> bool:
    """True while the session (family) is not revoked, not expired and not idle for too long.

    Every refresh token's expiry is capped at the session's 30-day maximum age, so once that passes
    no unexpired token is left and the access token stops working at once, not 15 minutes later.
    """
    now = utcnow()
    return bool(
        db.scalar(
            select(
                exists().where(
                    RefreshToken.family_id == session_id,
                    RefreshToken.user_id == user_id,
                    RefreshToken.revoked_at.is_(None),
                    RefreshToken.expires_at > now,
                    RefreshToken.last_active_at > now - IDLE_LIMIT,
                )
            )
        )
    )


def mark_active(db: Session, *, session_id: uuid.UUID) -> None:
    """The page reports real use: mouse, keyboard or touch (D251)."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == session_id, RefreshToken.revoked_at.is_(None))
        .values(last_active_at=utcnow())
    )
    db.commit()


def end_session_by_refresh_token(db: Session, *, raw: str, ip: str) -> bool:
    """Logout with the refresh cookie. Works even if that token was already rotated."""
    row = _find(db, raw)
    if row is None:
        db.rollback()
        return False
    return end_session(db, user_id=row.user_id, session_id=row.family_id, ip=ip)


def end_session(db: Session, *, user_id: uuid.UUID, session_id: uuid.UUID, ip: str) -> bool:
    now = utcnow()
    result = db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.family_id == session_id,
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    ended = bool(result.rowcount)  # type: ignore[attr-defined]
    if ended:
        record_event(
            db,
            AuditEvent.LOGGED_OUT,
            actor_user_id=user_id,
            details={"session": str(session_id), "ip": ip},
        )
    db.commit()
    return ended


def revoke_all(db: Session, *, user_id: uuid.UUID) -> int:
    """Revoke every refresh token of the user, inside the caller's transaction (no commit)."""
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    return int(result.rowcount)  # type: ignore[attr-defined]


def revoke_others(db: Session, *, user_id: uuid.UUID, keep_session_id: uuid.UUID | None) -> int:
    """Revoke every session of the user except one (no commit). None keeps nothing."""
    stmt = update(RefreshToken).where(
        RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)
    )
    if keep_session_id is not None:
        stmt = stmt.where(RefreshToken.family_id != keep_session_id)
    result = db.execute(stmt.values(revoked_at=utcnow()))
    return int(result.rowcount)  # type: ignore[attr-defined]


def end_all_sessions(db: Session, *, user_id: uuid.UUID, ip: str) -> int:
    """Sign out of all devices. They are also forgotten: the next sign-in asks for the code."""
    count = revoke_all(db, user_id=user_id)
    trusted_devices.forget_all(db, user_id)
    record_event(
        db, AuditEvent.LOGGED_OUT_ALL, actor_user_id=user_id, details={"revoked": count, "ip": ip}
    )
    db.commit()
    return count

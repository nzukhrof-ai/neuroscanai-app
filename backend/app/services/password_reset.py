"""Forgotten password: request a link, then choose a new password (SECURITY.md section 1).

- The request reply is the same whether or not the email has an account.
- The link token is 256-bit random, stored as SHA-256, single use, valid 30 minutes. A new request
  cancels older unused links.
- Completing a reset, in one transaction: sets the new password, clears the failed sign-in count
  and any lock, revokes every session, marks the email confirmed if it was not (only the owner of
  the address could open the link), and emails the owner that the password changed.
- A weak new password is refused without using up the link, so the user can try again.
"""

import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.mailer import OutgoingEmail
from app.core.passwords import hash_password, password_problems
from app.core.rate_limit import Limit, RateLimiter, email_subject
from app.core.time import utcnow
from app.models import EmailToken, EmailTokenPurpose, User
from app.services import trusted_devices
from app.services.account_emails import (
    RESET_LINK_MINUTES,
    password_changed_email,
    password_reset_email,
)
from app.services.accounts import find_user, hash_token
from app.services.audit import AuditEvent, record_event
from app.services.sessions import revoke_all

RESET_TOKEN_TTL = timedelta(minutes=RESET_LINK_MINUTES)
# Reset emails per address: at most 3 an hour, applied silently (the reply does not change).
RESET_MAIL_PER_EMAIL = Limit("reset-mail", 3, 60 * 60)


def _delete_unused_reset_tokens(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        delete(EmailToken).where(
            EmailToken.user_id == user_id,
            EmailToken.purpose == EmailTokenPurpose.RESET_PASSWORD,
            EmailToken.used_at.is_(None),
        )
    )


def request_reset(
    db: Session, limiter: RateLimiter, *, email: str, origin: str, ip: str
) -> list[OutgoingEmail]:
    email = normalize_email(email)
    may_send = limiter.allow(RESET_MAIL_PER_EMAIL, email_subject(email))  # before any write
    user = find_user(db, email)
    if user is None or not may_send:
        db.rollback()
        return []

    _delete_unused_reset_tokens(db, user.id)
    raw = secrets.token_urlsafe(32)
    db.add(
        EmailToken(
            user_id=user.id,
            purpose=EmailTokenPurpose.RESET_PASSWORD,
            token_hash=hash_token(raw),
            expires_at=utcnow() + RESET_TOKEN_TTL,
        )
    )
    record_event(db, AuditEvent.PASSWORD_RESET_REQUESTED, actor_user_id=user.id, details={"ip": ip})
    db.commit()
    return [password_reset_email(to=user.email, origin=origin, token=raw)]


class ResetOutcome(StrEnum):
    DONE = "done"
    BAD_LINK = "bad_link"
    # A label, not a secret: the S105/B105 markers mark the line as reviewed.
    WEAK_PASSWORD = "weak_password"  # noqa: S105  # nosec B105


@dataclass(frozen=True)
class ResetResult:
    outcome: ResetOutcome
    problems: list[str] = field(default_factory=list)
    emails: list[OutgoingEmail] = field(default_factory=list)


def complete_reset(db: Session, *, token: str, password: str, ip: str, origin: str) -> ResetResult:
    token_hash = hash_token(token)
    stored = db.scalar(
        select(EmailToken)
        .where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == EmailTokenPurpose.RESET_PASSWORD,
        )
        .with_for_update()
    )
    now = utcnow()
    if (
        stored is None
        or not hmac.compare_digest(stored.token_hash, token_hash)
        or stored.used_at is not None
        or stored.expires_at <= now
    ):
        db.rollback()
        return ResetResult(ResetOutcome.BAD_LINK)

    user = db.get(User, stored.user_id, with_for_update=True)
    if user is None:  # cannot happen: tokens are deleted with their user
        db.rollback()
        return ResetResult(ResetOutcome.BAD_LINK)

    problems = password_problems(password, email=user.email)
    if problems:
        db.rollback()  # the link stays valid
        return ResetResult(ResetOutcome.WEAK_PASSWORD, problems=problems)

    stored.used_at = now
    _delete_unused_reset_tokens(db, user.id)
    user.password_hash = hash_password(password)
    user.password_changed_at = now
    user.failed_login_count = 0
    user.locked_until = None
    if user.email_verified_at is None:
        user.email_verified_at = now
    ended = revoke_all(db, user_id=user.id)
    trusted_devices.forget_all(db, user.id)
    record_event(
        db,
        AuditEvent.PASSWORD_RESET_COMPLETED,
        actor_user_id=user.id,
        details={"revoked": ended, "ip": ip},  # same meaning as in logout-all
    )
    db.commit()
    return ResetResult(
        ResetOutcome.DONE, emails=[password_changed_email(to=user.email, origin=origin)]
    )

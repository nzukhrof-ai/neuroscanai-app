"""Accounts: register, confirm email, check a password at sign-in.

Rules (SECURITY.md section 1):
- Replies never reveal whether an email has an account. That covers the reply text, the status
  code, the response time (a dummy Argon2 check for unknown emails) and the lockout behaviour:
  failed sign-ins for emails without an account are counted in Redis and slowed down and locked
  exactly like real accounts.
- After 5 failed sign-ins in a row, every further attempt waits (1, 2, 4, 8, 16, then 30 s).
  After 10, the account is locked for 15 minutes and the owner gets an email. After a lock ends,
  3 more wrong passwords lock it again, for 30 minutes, then 60 minutes each time after that.
  A successful sign-in or a password reset (commit 4) clears everything.
- With the authenticator app on, a correct password is only the first step; wrong codes count
  toward the same lockout (app/services/two_factor.py).
- Tokens sent by email are random (256 bits) and only their SHA-256 is stored.

Functions here run inside one database transaction and commit it themselves. They return the
emails to send; the API layer sends them after the response.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum

from redis.exceptions import RedisError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.emails import normalize_email
from app.core.mailer import OutgoingEmail
from app.core.passwords import PasswordCheck, dummy_verify, hash_password, verify_password
from app.core.rate_limit import (
    Limit,
    RateLimiter,
    RedisContext,
    RedisUnavailableError,
    email_subject,
)
from app.core.time import utcnow
from app.models import EmailToken, EmailTokenPurpose, User, UserRole
from app.services import trusted_devices
from app.services.account_emails import (
    VERIFY_LINK_HOURS,
    account_exists_email,
    account_locked_email,
    verification_email,
)
from app.services.audit import AuditEvent, record_event

VERIFY_TOKEN_TTL = timedelta(hours=VERIFY_LINK_HOURS)

DELAY_AFTER_FAILURES = 5
LOCK_AFTER_FAILURES = 10
# After a lock ends, this many more wrong passwords lock the account again, for longer each time.
ATTEMPTS_BETWEEN_LOCKS = 3
LOCK_MINUTES = (15, 30, 60)  # first, second, third and every later lock
MAX_DELAY_SECONDS = 30
# How long Redis remembers failed sign-ins for an email that has no account.
UNKNOWN_EMAIL_MEMORY_SECONDS = 24 * 60 * 60

# Account emails (confirm, already exists) per address: at most 3 an hour, applied silently, so
# nobody can use the register or resend form to flood someone's inbox.
ACCOUNT_MAIL_PER_EMAIL = Limit("account-mail", 3, 60 * 60)
NAME_CHANGES_PER_USER = Limit("full-name-user", 60, 60 * 60)


# ------------------------------------------------------------------ helpers


def hash_token(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("ascii")).digest()


def _new_token() -> tuple[str, bytes]:
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def find_user(db: Session, email: str, *, for_update: bool = False) -> User | None:
    # lower(email) matches the unique index; stored emails are lowercase anyway.
    stmt = select(User).where(func.lower(User.email) == normalize_email(email))
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _issue_verify_token(db: Session, user: User) -> str:
    """A new confirm-email link. Older unused links for this user stop working."""
    db.execute(
        delete(EmailToken).where(
            EmailToken.user_id == user.id,
            EmailToken.purpose == EmailTokenPurpose.VERIFY_EMAIL,
            EmailToken.used_at.is_(None),
        )
    )
    raw, token_hash = _new_token()
    db.add(
        EmailToken(
            user_id=user.id,
            purpose=EmailTokenPurpose.VERIFY_EMAIL,
            token_hash=token_hash,
            expires_at=utcnow() + VERIFY_TOKEN_TTL,
        )
    )
    db.flush()
    return raw


# ------------------------------------------------------------------ register


def register(
    db: Session,
    limiter: RateLimiter,
    *,
    email: str,
    password: str,
    role: UserRole,
    origin: str,
    ip: str,
) -> list[OutgoingEmail]:
    """Create an unverified account, or quietly email the owner if the address is taken."""
    if role is UserRole.ADMIN:  # the request schema already refuses this; defence in depth
        raise ValueError("admin accounts cannot be self-registered")
    email = normalize_email(email)
    # Checked before any write, so an unreachable Redis refuses the request instead of failing
    # half-way. Counted for every attempt, existing account or not.
    may_send = limiter.allow(ACCOUNT_MAIL_PER_EMAIL, email_subject(email))
    password_hash = hash_password(password)  # always hashed, so both paths take the same time

    existing = find_user(db, email)
    if existing is None:
        user = User(email=email, password_hash=password_hash, role=role, consented_at=utcnow())
        db.add(user)
        try:
            db.flush()
        except IntegrityError:
            # Registered by another request at the same moment: treat as an existing account.
            db.rollback()
            return []
        raw = _issue_verify_token(db, user)
        record_event(
            db,
            AuditEvent.REGISTERED,
            actor_user_id=user.id,
            details={"role": role.value, "ip": ip},
        )
        db.commit()
        return [verification_email(to=email, origin=origin, token=raw)] if may_send else []

    if not may_send:
        return []
    if existing.is_email_verified:
        return [account_exists_email(to=email, origin=origin)]
    raw = _issue_verify_token(db, existing)
    db.commit()
    return [verification_email(to=email, origin=origin, token=raw)]


def resend_verification(
    db: Session, limiter: RateLimiter, *, email: str, origin: str
) -> list[OutgoingEmail]:
    user = find_user(db, email)
    if user is None or user.is_email_verified:
        return []
    if not limiter.allow(ACCOUNT_MAIL_PER_EMAIL, email_subject(email)):
        return []
    raw = _issue_verify_token(db, user)
    db.commit()
    return [verification_email(to=user.email, origin=origin, token=raw)]


def verify_email(db: Session, *, token: str, ip: str) -> bool:
    """Use a confirm-email link. False if it is unknown, used, expired or for another purpose."""
    token_hash = hash_token(token)
    stored = db.scalar(
        select(EmailToken)
        .where(
            EmailToken.token_hash == token_hash,
            EmailToken.purpose == EmailTokenPurpose.VERIFY_EMAIL,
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
        return False

    stored.used_at = now
    user = db.get(User, stored.user_id, with_for_update=True)
    if user is None:  # cannot happen: tokens are deleted with their user
        db.rollback()
        return False
    if user.email_verified_at is None:
        user.email_verified_at = now
        record_event(db, AuditEvent.EMAIL_VERIFIED, actor_user_id=user.id, details={"ip": ip})
    db.commit()
    return True


# ------------------------------------------------------------------ sign-in


def delay_for(failures: int) -> int:
    """Seconds to wait before checking a password, given the failures so far."""
    if failures < DELAY_AFTER_FAILURES:
        return 0
    return int(min(2 ** (failures - DELAY_AFTER_FAILURES), MAX_DELAY_SECONDS))


def lock_after(failures: int) -> timedelta | None:
    """How long to lock once the failure count reaches this value; None means no lock now.

    Locks at 10, 13, 16, ... failures, for 15, 30, then 60 minutes (60 from then on).
    """
    if failures < LOCK_AFTER_FAILURES:
        return None
    since_first = failures - LOCK_AFTER_FAILURES
    if since_first % ATTEMPTS_BETWEEN_LOCKS:
        return None
    lock_number = since_first // ATTEMPTS_BETWEEN_LOCKS
    return timedelta(minutes=LOCK_MINUTES[min(lock_number, len(LOCK_MINUTES) - 1)])


@dataclass(frozen=True)
class LoginGate:
    delay_seconds: int
    locked_for_seconds: int


def _gate(failures: int, locked_until: datetime | None, now: datetime) -> LoginGate:
    locked_for = 0
    if locked_until is not None and locked_until > now:
        locked_for = max(1, int((locked_until - now).total_seconds()))
    return LoginGate(delay_seconds=delay_for(failures), locked_for_seconds=locked_for)


class UnknownEmailFailures:
    """Failed sign-ins for emails without an account, kept in Redis (same rules as accounts)."""

    def __init__(self, redis: RedisContext) -> None:
        self._redis = redis

    def _keys(self, email: str) -> tuple[str, str]:
        subject = email_subject(email)
        return self._redis.key("login-fail", subject), self._redis.key("login-lock", subject)

    def gate(self, email: str) -> LoginGate:
        count_key, lock_key = self._keys(email)
        try:
            raw_count = self._redis.client.get(count_key)
            lock_ttl = int(self._redis.client.ttl(lock_key))
        except RedisError as exc:
            raise RedisUnavailableError from exc
        failures = int(raw_count) if raw_count is not None else 0
        return LoginGate(delay_seconds=delay_for(failures), locked_for_seconds=max(lock_ttl, 0))

    def record_failure(self, email: str) -> None:
        count_key, lock_key = self._keys(email)
        try:
            pipe = self._redis.client.pipeline()
            pipe.incr(count_key)
            pipe.expire(count_key, UNKNOWN_EMAIL_MEMORY_SECONDS)
            failures = int(pipe.execute()[0])
            duration = lock_after(failures)
            if duration is not None:
                self._redis.client.set(lock_key, "1", ex=int(duration.total_seconds()))
        except RedisError as exc:
            raise RedisUnavailableError from exc


def login_gate(db: Session, unknown: UnknownEmailFailures, email: str) -> LoginGate:
    """How long to wait before checking, and whether the account is locked. Reads only."""
    user = find_user(db, email)
    gate = (
        unknown.gate(email)
        if user is None
        else _gate(user.failed_login_count, user.locked_until, utcnow())
    )
    db.rollback()  # end the read transaction; nothing is held open during the wait
    return gate


class LoginOutcome(StrEnum):
    SUCCESS = "success"
    WRONG_CREDENTIALS = "wrong_credentials"
    LOCKED = "locked"
    EMAIL_NOT_VERIFIED = "email_not_verified"
    # Password right, and the account has the authenticator app on: a code is needed next.
    CODE_REQUIRED = "code_required"


@dataclass(frozen=True)
class LoginResult:
    outcome: LoginOutcome
    user_id: uuid.UUID | None = None
    retry_after: int = 0
    emails: list[OutgoingEmail] = field(default_factory=list)


def locked_for(user: User) -> int:
    """Seconds the account stays locked; 0 if it is not locked."""
    return _gate(user.failed_login_count, user.locked_until, utcnow()).locked_for_seconds


def record_failed_attempt(
    db: Session, user: User, *, reason: str, ip: str, origin: str
) -> list[OutgoingEmail]:
    """Count one failed attempt (wrong password or wrong 2FA code) and lock if it is time.

    Runs inside the caller's transaction (no commit); the caller holds the user row lock.
    Returns the "account locked" email when this attempt locks the account.
    """
    user.failed_login_count += 1
    emails: list[OutgoingEmail] = []
    record_event(
        db, AuditEvent.LOGIN_FAILED, actor_user_id=user.id, details={"reason": reason, "ip": ip}
    )
    duration = lock_after(user.failed_login_count)
    if duration is not None:
        minutes = int(duration.total_seconds() // 60)
        user.locked_until = utcnow() + duration
        trusted_devices.forget_all(db, user.id)  # somebody is guessing: ask for the code again
        record_event(
            db,
            AuditEvent.ACCOUNT_LOCKED,
            actor_user_id=user.id,
            details={"failures": user.failed_login_count, "minutes": minutes, "ip": ip},
        )
        # The owner is emailed at every lock; locks are at least 15 minutes apart.
        emails.append(account_locked_email(to=user.email, origin=origin, minutes=minutes))
    return emails


def clear_failures(user: User) -> None:
    user.failed_login_count = 0
    user.locked_until = None


def check_password(user: User, password: str) -> PasswordCheck:
    """Accounts without a password (Google only) do the same work and never match."""
    if user.password_hash is None:
        dummy_verify(password)
        return PasswordCheck(ok=False, needs_rehash=False)
    return verify_password(user.password_hash, password)


def attempt_login(
    db: Session,
    unknown: UnknownEmailFailures,
    *,
    email: str,
    password: str,
    ip: str,
    origin: str,
) -> LoginResult:
    """Check the password and update the failure counter. Locks the user row while it runs."""
    email = normalize_email(email)
    user = find_user(db, email, for_update=True)

    if user is None:
        gate = unknown.gate(email)
        if gate.locked_for_seconds:
            record_event(db, AuditEvent.LOGIN_FAILED, details={"reason": "locked", "ip": ip})
            db.commit()
            return LoginResult(LoginOutcome.LOCKED, retry_after=gate.locked_for_seconds)
        dummy_verify(password)
        unknown.record_failure(email)
        record_event(db, AuditEvent.LOGIN_FAILED, details={"reason": "unknown_email", "ip": ip})
        db.commit()
        return LoginResult(LoginOutcome.WRONG_CREDENTIALS)

    lock_seconds = locked_for(user)
    if lock_seconds:
        record_event(
            db,
            AuditEvent.LOGIN_FAILED,
            actor_user_id=user.id,
            details={"reason": "locked", "ip": ip},
        )
        db.commit()
        return LoginResult(LoginOutcome.LOCKED, retry_after=lock_seconds)

    check = check_password(user, password)
    if not check.ok:
        emails = record_failed_attempt(db, user, reason="wrong_password", ip=ip, origin=origin)
        db.commit()
        return LoginResult(LoginOutcome.WRONG_CREDENTIALS, emails=emails)

    # Correct password.
    if check.needs_rehash:
        user.password_hash = hash_password(password)
    if user.has_totp and user.is_email_verified:
        # The failure count is NOT cleared here: wrong codes count toward the same lockout, and
        # someone who knows the password must not be able to reset it between code guesses.
        # Only a completed sign-in (password and code) clears it.
        record_event(db, AuditEvent.LOGIN_CODE_REQUIRED, actor_user_id=user.id, details={"ip": ip})
        db.commit()
        return LoginResult(LoginOutcome.CODE_REQUIRED, user_id=user.id)

    clear_failures(user)
    if not user.is_email_verified:
        record_event(
            db,
            AuditEvent.LOGIN_FAILED,
            actor_user_id=user.id,
            details={"reason": "email_not_verified", "ip": ip},
        )
        db.commit()
        return LoginResult(LoginOutcome.EMAIL_NOT_VERIFIED)

    record_event(db, AuditEvent.LOGIN_SUCCEEDED, actor_user_id=user.id, details={"ip": ip})
    db.commit()
    return LoginResult(LoginOutcome.SUCCESS, user_id=user.id)


def dismiss_two_factor_tip(db: Session, *, user: User) -> None:
    if user.two_factor_tip_dismissed_at is None:
        user.two_factor_tip_dismissed_at = utcnow()
        db.commit()


def set_full_name(db: Session, limiter: RateLimiter, *, user: User, full_name: str | None) -> None:
    """Saving the same name again changes nothing. The log says that it changed, never the name."""
    limiter.hit(NAME_CHANGES_PER_USER, str(user.id))
    if user.full_name == full_name:
        return
    user.full_name = full_name
    record_event(db, AuditEvent.NAME_CHANGED, actor_user_id=user.id)
    db.commit()

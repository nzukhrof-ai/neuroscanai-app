"""Two-factor authentication with an authenticator app (SECURITY.md section 2).

Turning it on: the user confirms their password, gets a new secret (as a QR link), and confirms
with a code from the app before anything changes. Only then is it on; the 10 recovery codes are
returned once, and the user's other sessions end.

Signing in with it on: a correct password returns "code required" and a short-lived, single-use
login challenge (kept in Redis, cookie in the browser). The code, or a recovery code, completes
the sign-in. Wrong codes count toward the same lockout as wrong passwords (agreed in the M2 plan),
and a correct password alone never clears that count.

Changing settings (turn off, new recovery codes) needs the password again AND a current code, so a
stolen session cookie alone cannot weaken the account. Accounts without a password (Google only)
must have signed in within the last 10 minutes instead.

Functions take the user row locked (SELECT ... FOR UPDATE) and commit themselves.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

from redis.exceptions import RedisError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import totp
from app.core.crypto import FieldCipher
from app.core.mailer import OutgoingEmail
from app.core.rate_limit import RedisContext, RedisUnavailableError
from app.core.time import utcnow
from app.models import RecoveryCode, User, UserRole
from app.services import sessions, trusted_devices
from app.services.account_emails import (
    recovery_code_used_email,
    recovery_codes_regenerated_email,
    two_factor_disabled_email,
    two_factor_enabled_email,
)
from app.services.accounts import (
    LoginGate,
    check_password,
    clear_failures,
    delay_for,
    locked_for,
    record_failed_attempt,
)
from app.services.audit import AuditEvent, DetailValue, record_event

RECENT_SIGN_IN = timedelta(minutes=10)
CHALLENGE_TTL_SECONDS = 5 * 60
CHALLENGE_MAX_WRONG_CODES = 5


def secret_context(user_id: uuid.UUID) -> str:
    return f"users.totp_secret:{user_id}"


def lock_user(db: Session, user_id: uuid.UUID, *, rows_may_be_added: bool = False) -> User | None:
    """The user as stored now, not as read earlier in this request: otherwise two requests at the
    same moment could both use one code. `rows_may_be_added`: others may still add rows that point
    to the user (the worker storing a result); uploads wait for the lock either way."""
    return db.scalar(
        select(User)
        .where(User.id == user_id)
        .with_for_update(key_share=rows_may_be_added)
        .execution_options(populate_existing=True)
    )


def _decrypt_secret(cipher: FieldCipher, user: User) -> str:
    if user.totp_secret_enc is None:
        raise RuntimeError("no authenticator secret stored")
    return cipher.decrypt(user.totp_secret_enc, context=secret_context(user.id)).decode("ascii")


def _store_recovery_codes(db: Session, user: User) -> list[str]:
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = totp.new_recovery_codes()
    for code in codes:
        normalized = totp.normalize_recovery_code(code)
        if normalized is None:  # cannot happen: the codes come from the same alphabet
            raise RuntimeError("generated recovery code does not normalize")
        db.add(RecoveryCode(user_id=user.id, code_hash=totp.hash_recovery_code(normalized)))
    db.flush()
    return codes


def unused_recovery_codes(db: Session, user_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(RecoveryCode)
            .where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
        )
        or 0
    )


# ------------------------------------------------------------------ outcomes


class Outcome(StrEnum):
    OK = "ok"
    # A label, not a secret: the S105/B105 markers mark the line as reviewed.
    WRONG_PASSWORD = "wrong_password"  # noqa: S105  # nosec B105
    WRONG_CODE = "wrong_code"
    LOCKED = "locked"
    SIGN_IN_AGAIN = "sign_in_again"  # account without password, last sign-in too long ago
    ALREADY_ON = "already_on"
    NOT_ON = "not_on"
    NOT_STARTED = "not_started"
    ADMIN_NEEDS_2FA = "admin_needs_2fa"
    CODE_NEEDED = "code_needed"  # the app is on and no code was sent


@dataclass(frozen=True)
class Result:
    outcome: Outcome
    retry_after: int = 0
    emails: list[OutgoingEmail] = field(default_factory=list)
    otpauth_uri: str | None = None
    secret: str | None = None
    recovery_codes: list[str] = field(default_factory=list)


def _reauthenticate(
    db: Session,
    user: User,
    *,
    password: str | None,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    """Confirm it is really the account owner. A wrong password counts toward the lockout."""
    lock_seconds = locked_for(user)
    if lock_seconds:
        return Result(Outcome.LOCKED, retry_after=lock_seconds)
    if user.password_hash is None:
        started = sessions.session_started_at(db, session_id)
        if started is None or utcnow() - started > RECENT_SIGN_IN:
            return Result(Outcome.SIGN_IN_AGAIN)
        return Result(Outcome.OK)
    if not password or not check_password(user, password).ok:
        emails = record_failed_attempt(
            db, user, reason="wrong_password_reauth", ip=ip, origin=origin
        )
        return Result(Outcome.WRONG_PASSWORD, emails=emails)
    return Result(Outcome.OK)


class Factor(StrEnum):
    AUTHENTICATOR = "authenticator"
    RECOVERY_CODE = "recovery_code"


def _check_second_factor(db: Session, cipher: FieldCipher, user: User, code: str) -> Factor | None:
    """A current authenticator code or an unused recovery code; marks it used. No commit."""
    step = totp.matching_step(
        _decrypt_secret(cipher, user), code, last_used_step=user.totp_last_step
    )
    if step is not None:
        user.totp_last_step = step
        return Factor.AUTHENTICATOR
    normalized = totp.normalize_recovery_code(code)
    if normalized is None:
        return None
    row = db.scalar(
        select(RecoveryCode)
        .where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == totp.hash_recovery_code(normalized),
            RecoveryCode.used_at.is_(None),
        )
        .with_for_update()
    )
    if row is None:
        return None
    row.used_at = utcnow()
    return Factor.RECOVERY_CODE


# ------------------------------------------------------------------ settings


def start_setup(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    password: str | None,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    """A new secret, stored encrypted but not active until confirmed with a code."""
    if user.has_totp:
        db.rollback()
        return Result(Outcome.ALREADY_ON)
    check = _reauthenticate(
        db, user, password=password, session_id=session_id, ip=ip, origin=origin
    )
    if check.outcome is not Outcome.OK:
        db.commit()  # keeps the counted failure
        return check
    secret = totp.new_secret()
    user.totp_secret_enc = cipher.encrypt(secret.encode("ascii"), context=secret_context(user.id))
    user.totp_last_step = None
    record_event(db, AuditEvent.TWO_FACTOR_SETUP_STARTED, actor_user_id=user.id, details={"ip": ip})
    db.commit()
    return Result(Outcome.OK, otpauth_uri=totp.provisioning_uri(secret, user.email), secret=secret)


def confirm_setup(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    code: str,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    """Turn the app on once a code proves it was set up. Wrong codes here are not counted:
    the secret was just made for this session, so guessing gains nothing."""
    if user.has_totp:
        db.rollback()
        return Result(Outcome.ALREADY_ON)
    if user.totp_secret_enc is None:
        db.rollback()
        return Result(Outcome.NOT_STARTED)
    step = totp.matching_step(_decrypt_secret(cipher, user), code, last_used_step=None)
    if step is None:
        db.rollback()
        return Result(Outcome.WRONG_CODE)
    user.totp_enabled_at = utcnow()
    user.totp_last_step = step
    codes = _store_recovery_codes(db, user)
    ended = sessions.revoke_others(db, user_id=user.id, keep_session_id=session_id)
    record_event(
        db,
        AuditEvent.TWO_FACTOR_ENABLED,
        actor_user_id=user.id,
        details={"ip": ip, "other_sessions_ended": ended},
    )
    db.commit()
    return Result(
        Outcome.OK,
        recovery_codes=codes,
        emails=[two_factor_enabled_email(to=user.email, origin=origin)],
    )


def confirm_owner(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    password: str | None,
    code: str | None,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    """For anything a stolen session alone must not be able to do: the password again (or a recent
    sign-in) and, with the app on, a current code. The caller locked the user row and commits, also
    after a refusal, so that wrong answers stay counted."""
    if user.has_totp and code is None:
        return Result(Outcome.CODE_NEEDED)
    check = _reauthenticate(
        db, user, password=password, session_id=session_id, ip=ip, origin=origin
    )
    if check.outcome is not Outcome.OK or not user.has_totp or code is None:
        return check
    if _check_second_factor(db, cipher, user, code) is None:
        emails = record_failed_attempt(db, user, reason="wrong_code", ip=ip, origin=origin)
        return Result(Outcome.WRONG_CODE, emails=emails)
    return Result(Outcome.OK)


def _guarded_change(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    password: str | None,
    code: str,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    """Password again (or a recent sign-in) and a current code; wrong ones are counted."""
    if not user.has_totp:
        return Result(Outcome.NOT_ON)
    return confirm_owner(
        db, cipher, user, password=password, code=code, session_id=session_id, ip=ip, origin=origin
    )


def disable(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    password: str | None,
    code: str,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    if user.role is UserRole.ADMIN:
        db.rollback()
        return Result(Outcome.ADMIN_NEEDS_2FA)
    check = _guarded_change(
        db, cipher, user, password=password, code=code, session_id=session_id, ip=ip, origin=origin
    )
    if check.outcome is not Outcome.OK:
        db.commit()  # keeps counted failures and a used recovery code
        return check
    _turn_off(db, user)
    ended = sessions.revoke_others(db, user_id=user.id, keep_session_id=session_id)
    record_event(
        db,
        AuditEvent.TWO_FACTOR_DISABLED,
        actor_user_id=user.id,
        details={"ip": ip, "other_sessions_ended": ended},
    )
    db.commit()
    return Result(Outcome.OK, emails=[two_factor_disabled_email(to=user.email, origin=origin)])


def _turn_off(db: Session, user: User) -> None:
    user.totp_enabled_at = None
    user.totp_secret_enc = None
    user.totp_last_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    trusted_devices.forget_all(db, user.id)


def regenerate_recovery_codes(
    db: Session,
    cipher: FieldCipher,
    user: User,
    *,
    password: str | None,
    code: str,
    session_id: uuid.UUID,
    ip: str,
    origin: str,
) -> Result:
    check = _guarded_change(
        db, cipher, user, password=password, code=code, session_id=session_id, ip=ip, origin=origin
    )
    if check.outcome is not Outcome.OK:
        db.commit()
        return check
    codes = _store_recovery_codes(db, user)
    record_event(
        db, AuditEvent.RECOVERY_CODES_REGENERATED, actor_user_id=user.id, details={"ip": ip}
    )
    db.commit()
    return Result(
        Outcome.OK,
        recovery_codes=codes,
        emails=[recovery_codes_regenerated_email(to=user.email, origin=origin)],
    )


# ------------------------------------------------------------------ sign-in, second step


@dataclass(frozen=True)
class Challenge:
    user_id: uuid.UUID
    password_changed_at: str


class LoginChallenges:
    """Single-use sign-in challenges between the password step and the code step.

    Redis holds only the SHA-256 of the random value in the cookie, the user id, the time the
    password was last changed (a reset in between cancels the challenge) and the wrong-code count.
    """

    def __init__(self, redis: RedisContext) -> None:
        self._redis = redis

    def _key(self, raw: str) -> str:
        digest = hashlib.sha256(raw.encode("ascii", errors="replace")).hexdigest()
        return self._redis.key("login-code", digest)

    def create(self, user: User) -> str:
        raw = secrets.token_urlsafe(32)
        key = self._key(raw)
        try:
            pipe = self._redis.client.pipeline()
            pipe.hset(
                key,
                mapping={
                    "user": str(user.id),
                    "pwc": user.password_changed_at.isoformat(),
                    "wrong": 0,
                },
            )
            pipe.expire(key, CHALLENGE_TTL_SECONDS)
            pipe.execute()
        except RedisError as exc:
            raise RedisUnavailableError from exc
        return raw

    def get(self, raw: str) -> Challenge | None:
        if not raw or len(raw) > 100:
            return None
        try:
            data: dict[str, str] = self._redis.client.hgetall(self._key(raw))  # type: ignore[assignment]
        except RedisError as exc:
            raise RedisUnavailableError from exc
        if not data or "user" not in data:
            return None
        try:
            return Challenge(user_id=uuid.UUID(data["user"]), password_changed_at=data["pwc"])
        except (KeyError, ValueError):
            return None

    def count_wrong(self, raw: str) -> int:
        try:
            return int(self._redis.client.hincrby(self._key(raw), "wrong", 1))
        except RedisError as exc:
            raise RedisUnavailableError from exc

    def delete(self, raw: str) -> None:
        try:
            self._redis.client.delete(self._key(raw))
        except RedisError as exc:
            raise RedisUnavailableError from exc


def _challenge_matches(user: User | None, challenge: Challenge) -> bool:
    return (
        user is not None
        and user.has_totp
        and user.is_email_verified
        and user.password_changed_at.isoformat() == challenge.password_changed_at
    )


def code_gate(db: Session, challenges: LoginChallenges, raw: str) -> LoginGate | None:
    """Wait and lock state before a code is checked (same schedule as passwords). Reads only."""
    challenge = challenges.get(raw)
    user = db.get(User, challenge.user_id) if challenge else None
    gate = (
        LoginGate(
            delay_seconds=delay_for(user.failed_login_count), locked_for_seconds=locked_for(user)
        )
        if user
        else None
    )
    db.rollback()
    return gate


class CodeOutcome(StrEnum):
    SUCCESS = "success"
    WRONG_CODE = "wrong_code"
    LOCKED = "locked"
    EXPIRED = "expired"  # no valid challenge: sign in with the password again


@dataclass(frozen=True)
class CodeResult:
    outcome: CodeOutcome
    user_id: uuid.UUID | None = None
    retry_after: int = 0
    challenge_ended: bool = False
    emails: list[OutgoingEmail] = field(default_factory=list)
    device_cookie: str | None = None  # "Remember this device" was asked for, and is allowed


def sign_in_remembered(
    db: Session, user_id: uuid.UUID, *, cookie: str | None, secret: str, ip: str
) -> bool:
    """After the password (or Google): may this browser skip the code (D252)? Never for admins.

    True: this is a completed sign-in. False: ask for the code as usual."""
    if not cookie:
        return False
    user = lock_user(db, user_id)
    if (
        user is None
        or user.role is UserRole.ADMIN
        or not user.has_totp
        or not user.is_email_verified
        or locked_for(user)
        or not trusted_devices.is_remembered(db, user_id=user_id, cookie=cookie, secret=secret)
    ):
        db.rollback()
        return False
    clear_failures(user)
    record_event(
        db,
        AuditEvent.LOGIN_SUCCEEDED,
        actor_user_id=user_id,
        details={"ip": ip, "method": "remembered_device"},
    )
    db.commit()
    return True


def complete_login(
    db: Session,
    cipher: FieldCipher,
    challenges: LoginChallenges,
    *,
    raw_challenge: str,
    code: str,
    ip: str,
    origin: str,
    remember_with: str | None = None,
) -> CodeResult:
    """`remember_with`: the server's secret, when the user ticked "Remember this device" (D252)."""
    challenge = challenges.get(raw_challenge)
    if challenge is None:
        return CodeResult(CodeOutcome.EXPIRED, challenge_ended=True)
    user = lock_user(db, challenge.user_id)
    if user is None or not _challenge_matches(user, challenge):
        db.rollback()
        challenges.delete(raw_challenge)
        return CodeResult(CodeOutcome.EXPIRED, challenge_ended=True)

    lock_seconds = locked_for(user)
    if lock_seconds:
        record_event(
            db,
            AuditEvent.LOGIN_FAILED,
            actor_user_id=user.id,
            details={"reason": "locked", "ip": ip},
        )
        db.commit()
        challenges.delete(raw_challenge)
        return CodeResult(CodeOutcome.LOCKED, retry_after=lock_seconds, challenge_ended=True)

    factor = _check_second_factor(db, cipher, user, code)
    if factor is None:
        failure_emails = record_failed_attempt(db, user, reason="wrong_code", ip=ip, origin=origin)
        db.commit()
        ended = (
            challenges.count_wrong(raw_challenge) >= CHALLENGE_MAX_WRONG_CODES
            or locked_for(user) > 0
        )
        if ended:
            challenges.delete(raw_challenge)
        return CodeResult(CodeOutcome.WRONG_CODE, challenge_ended=ended, emails=failure_emails)

    clear_failures(user)
    emails: list[OutgoingEmail] = []
    record_event(
        db,
        AuditEvent.LOGIN_SUCCEEDED,
        actor_user_id=user.id,
        details={"ip": ip, "method": str(factor)},
    )
    if factor is Factor.RECOVERY_CODE:
        db.flush()
        remaining = unused_recovery_codes(db, user.id)
        record_event(
            db,
            AuditEvent.RECOVERY_CODE_USED,
            actor_user_id=user.id,
            details={"ip": ip, "remaining": remaining},
        )
        emails.append(recovery_code_used_email(to=user.email, origin=origin, remaining=remaining))
    device_cookie = None
    if remember_with is not None and user.role is not UserRole.ADMIN:
        device_cookie = trusted_devices.remember(db, user_id=user.id, secret=remember_with, ip=ip)
    db.commit()
    challenges.delete(raw_challenge)
    return CodeResult(
        CodeOutcome.SUCCESS,
        user_id=user.id,
        challenge_ended=True,
        emails=emails,
        device_cookie=device_cookie,
    )


# ------------------------------------------------------------------ for administrators


def reset_by_administrator(
    db: Session,
    user: User,
    *,
    origin: str,
    actor_user_id: uuid.UUID | None = None,
    details: dict[str, DetailValue] | None = None,
) -> list[OutgoingEmail]:
    """Turn the app off for someone who lost their phone and codes. Ends every session.

    Admins must be changed to another role first (the database requires 2FA for admins).
    Without an actor: on the command line.
    """
    if user.role is UserRole.ADMIN:
        raise ValueError("Change the admin's role first; admins must have two-factor on.")
    _turn_off(db, user)
    ended = sessions.revoke_all(db, user_id=user.id)
    record_event(
        db,
        AuditEvent.TWO_FACTOR_RESET,
        actor_user_id=actor_user_id,
        details={
            "user": str(user.id),
            "sessions_ended": ended,
            **(details or {"via": "command_line"}),
        },
    )
    db.commit()
    return [two_factor_disabled_email(to=user.email, origin=origin, by_administrator=True)]

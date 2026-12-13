"""Sign in with Google: what happens after Google says who the person is (SECURITY.md section 3).

1. Start: random state, nonce and PKCE verifier are kept in Redis for 10 minutes under the state's
   SHA-256, together with the hash of a random "browser binding" value that goes into a cookie.
   The callback must bring the same state AND the same cookie, so a sign-in started in one browser
   cannot be finished in another (login CSRF), and each state works once.
2. Google account already linked: sign in. If the account has the authenticator app on, the code
   step follows exactly as after a password (2FA still applies, SECURITY.md section 3).
3. Not linked, and an account with the same email exists: link only after that account's password
   is entered once (owner's decision), and only if Google says the email is verified. The owner gets
   an email. A wrong password counts toward the lockout. Someone who forgot the password (or an
   account someone else registered with this email and never confirmed) uses password reset first.
4. No account: a "finish sign-up" step collects consent and the role (clinician or researcher).
   The new account has no password; it can set one later with password reset.

Pending steps 3 and 4 are kept in Redis for 10 minutes (only a hash of the cookie value as key).
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.google_oidc import GoogleIdentity
from app.core.mailer import OutgoingEmail
from app.core.rate_limit import RedisContext, RedisUnavailableError
from app.core.time import utcnow
from app.models import ExternalIdentity, IdentityProvider, User, UserRole
from app.services.account_emails import google_linked_email
from app.services.accounts import (
    check_password,
    clear_failures,
    find_user,
    locked_for,
    record_failed_attempt,
)
from app.services.audit import AuditEvent, record_event

FLOW_TTL_SECONDS = 10 * 60
PENDING_TTL_SECONDS = 10 * 60


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode("ascii", errors="replace")).hexdigest()


# ------------------------------------------------------------------ start and callback


@dataclass(frozen=True)
class StartedFlow:
    state: str
    nonce: str
    code_verifier: str
    browser_binding: str  # goes into the flow cookie


@dataclass(frozen=True)
class FlowSecrets:
    nonce: str
    code_verifier: str


class GoogleFlows:
    def __init__(self, redis: RedisContext) -> None:
        self._redis = redis

    def start(self) -> StartedFlow:
        flow = StartedFlow(
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(64),  # 86 characters, within RFC 7636's 43-128
            browser_binding=secrets.token_urlsafe(32),
        )
        key = self._redis.key("google-flow", _digest(flow.state))
        try:
            pipe = self._redis.client.pipeline()
            pipe.hset(
                key,
                mapping={
                    "binding": _digest(flow.browser_binding),
                    "nonce": flow.nonce,
                    "verifier": flow.code_verifier,
                },
            )
            pipe.expire(key, FLOW_TTL_SECONDS)
            pipe.execute()
        except RedisError as exc:
            raise RedisUnavailableError from exc
        return flow

    def take(self, *, state: str, browser_binding: str) -> FlowSecrets | None:
        """The flow's secrets, once. None if the state is unknown, used or expired, or if the
        callback arrived in another browser than the one that started the sign-in."""
        if not state or not browser_binding or len(state) > 200 or len(browser_binding) > 200:
            return None
        key = self._redis.key("google-flow", _digest(state))
        try:
            pipe = self._redis.client.pipeline()  # read and delete together: single use
            pipe.hgetall(key)
            pipe.delete(key)
            data: dict[str, str] = pipe.execute()[0]
        except RedisError as exc:
            raise RedisUnavailableError from exc
        if not data or not hmac.compare_digest(data.get("binding", ""), _digest(browser_binding)):
            return None
        return FlowSecrets(nonce=data["nonce"], code_verifier=data["verifier"])


class PendingKind(StrEnum):
    LINK = "link"
    SIGN_UP = "sign_up"


@dataclass(frozen=True)
class Pending:
    kind: PendingKind
    subject: str
    email: str
    user_id: uuid.UUID | None  # LINK only


class PendingSteps:
    def __init__(self, redis: RedisContext) -> None:
        self._redis = redis

    def _key(self, raw: str) -> str:
        return self._redis.key("google-pending", _digest(raw))

    def create(self, pending: Pending) -> str:
        raw = secrets.token_urlsafe(32)
        try:
            pipe = self._redis.client.pipeline()
            pipe.hset(
                self._key(raw),
                mapping={
                    "kind": pending.kind.value,
                    "sub": pending.subject,
                    "email": pending.email,
                    **({"user": str(pending.user_id)} if pending.user_id is not None else {}),
                },
            )
            pipe.expire(self._key(raw), PENDING_TTL_SECONDS)
            pipe.execute()
        except RedisError as exc:
            raise RedisUnavailableError from exc
        return raw

    def get(self, raw: str) -> Pending | None:
        if not raw or len(raw) > 100:
            return None
        try:
            data: dict[str, str] = self._redis.client.hgetall(self._key(raw))  # type: ignore[assignment]
        except RedisError as exc:
            raise RedisUnavailableError from exc
        try:
            return Pending(
                kind=PendingKind(data["kind"]),
                subject=data["sub"],
                email=data["email"],
                user_id=uuid.UUID(data["user"]) if "user" in data else None,
            )
        except (KeyError, ValueError):
            return None

    def delete(self, raw: str) -> None:
        try:
            self._redis.client.delete(self._key(raw))
        except RedisError as exc:
            raise RedisUnavailableError from exc


# ------------------------------------------------------------------ decisions


class Decision(StrEnum):
    SIGN_IN = "sign_in"  # linked account: session, or code step if 2FA is on
    LINK_NEEDED = "link_needed"  # an account has this email: its password is needed once
    SIGN_UP_NEEDED = "sign_up_needed"
    EMAIL_NOT_VERIFIED = "email_not_verified"  # Google has not verified the address
    OTHER_GOOGLE_ACCOUNT = "other_google_account"  # this account is linked to another one
    CANNOT_LINK = "cannot_link"  # account without a password and without this link


@dataclass(frozen=True)
class CallbackResult:
    decision: Decision
    user_id: uuid.UUID | None = None
    needs_code: bool = False
    pending: Pending | None = None


def _identity(db: Session, subject: str) -> ExternalIdentity | None:
    return db.scalar(
        select(ExternalIdentity)
        .where(
            ExternalIdentity.provider == IdentityProvider.GOOGLE,
            ExternalIdentity.subject == subject,
        )
        .with_for_update()
    )


def _signed_in(db: Session, user: User, *, ip: str) -> CallbackResult:
    """Google proved who it is. Same rules as a correct password (accounts.attempt_login)."""
    if user.has_totp:
        record_event(
            db,
            AuditEvent.LOGIN_CODE_REQUIRED,
            actor_user_id=user.id,
            details={"ip": ip, "method": "google"},
        )
        db.commit()
        return CallbackResult(Decision.SIGN_IN, user_id=user.id, needs_code=True)
    # Google sign-in works while password sign-in is locked: the lock is against password
    # guessing, and Google is a separate proof. With 2FA on, the code step still checks the lock.
    clear_failures(user)
    record_event(
        db,
        AuditEvent.LOGIN_SUCCEEDED,
        actor_user_id=user.id,
        details={"ip": ip, "method": "google"},
    )
    db.commit()
    return CallbackResult(Decision.SIGN_IN, user_id=user.id)


def decide(db: Session, google: GoogleIdentity, *, ip: str) -> CallbackResult:
    """What to do with a verified Google identity. Commits."""
    linked = _identity(db, google.subject)
    if linked is not None:
        user = db.scalar(select(User).where(User.id == linked.user_id).with_for_update())
        if user is None:  # cannot happen: the link is deleted with the user
            db.rollback()
            return CallbackResult(Decision.CANNOT_LINK)
        linked.email = google.email[:320]
        linked.last_used_at = utcnow()
        return _signed_in(db, user, ip=ip)

    if not google.email_verified:
        _failed(db, "google_email_not_verified", ip)
        return CallbackResult(Decision.EMAIL_NOT_VERIFIED)

    user = find_user(db, google.email)
    if user is None:
        db.rollback()
        return CallbackResult(
            Decision.SIGN_UP_NEEDED,
            pending=Pending(PendingKind.SIGN_UP, google.subject, google.email, None),
        )
    has_google = db.scalar(
        select(ExternalIdentity.id).where(
            ExternalIdentity.user_id == user.id,
            ExternalIdentity.provider == IdentityProvider.GOOGLE,
        )
    )
    if has_google is not None:
        _failed(db, "google_other_account", ip, user.id)
        return CallbackResult(Decision.OTHER_GOOGLE_ACCOUNT)
    if user.password_hash is None:
        _failed(db, "google_cannot_link", ip, user.id)
        return CallbackResult(Decision.CANNOT_LINK)
    db.rollback()
    return CallbackResult(
        Decision.LINK_NEEDED,
        pending=Pending(PendingKind.LINK, google.subject, google.email, user.id),
    )


def _failed(db: Session, reason: str, ip: str, user_id: uuid.UUID | None = None) -> None:
    record_event(
        db, AuditEvent.LOGIN_FAILED, actor_user_id=user_id, details={"reason": reason, "ip": ip}
    )
    db.commit()


# ------------------------------------------------------------------ finishing link and sign-up


class FinishOutcome(StrEnum):
    SUCCESS = "success"
    CODE_REQUIRED = "code_required"
    WRONG_PASSWORD = "wrong_password"  # noqa: S105  # nosec B105
    LOCKED = "locked"
    EXPIRED = "expired"  # pending step gone or no longer fits: start again with Google
    EMAIL_TAKEN = "email_taken"


@dataclass(frozen=True)
class FinishResult:
    outcome: FinishOutcome
    user_id: uuid.UUID | None = None
    retry_after: int = 0
    emails: list[OutgoingEmail] = field(default_factory=list)


def finish_link(
    db: Session, pending: Pending, *, password: str, ip: str, origin: str
) -> FinishResult:
    if pending.kind is not PendingKind.LINK or pending.user_id is None:
        return FinishResult(FinishOutcome.EXPIRED)
    user = db.scalar(select(User).where(User.id == pending.user_id).with_for_update())
    if user is None or user.email != pending.email or user.password_hash is None:
        db.rollback()
        return FinishResult(FinishOutcome.EXPIRED)
    lock_seconds = locked_for(user)
    if lock_seconds:
        db.rollback()
        return FinishResult(FinishOutcome.LOCKED, retry_after=lock_seconds)
    if not check_password(user, password).ok:
        emails = record_failed_attempt(
            db, user, reason="wrong_password_google_link", ip=ip, origin=origin
        )
        db.commit()
        return FinishResult(FinishOutcome.WRONG_PASSWORD, emails=emails)

    db.add(
        ExternalIdentity(
            user_id=user.id,
            provider=IdentityProvider.GOOGLE,
            subject=pending.subject,
            email=pending.email,
            last_used_at=utcnow(),
        )
    )
    try:
        db.flush()
    except IntegrityError:  # linked meanwhile, to this or another account
        db.rollback()
        return FinishResult(FinishOutcome.EXPIRED)
    if not user.is_email_verified:
        # The password proves the account; Google proves the address.
        user.email_verified_at = utcnow()
    record_event(db, AuditEvent.GOOGLE_LINKED, actor_user_id=user.id, details={"ip": ip})
    emails = [google_linked_email(to=user.email, origin=origin)]
    result = _signed_in(db, user, ip=ip)
    outcome = FinishOutcome.CODE_REQUIRED if result.needs_code else FinishOutcome.SUCCESS
    return FinishResult(outcome, user_id=user.id, emails=emails)


def finish_sign_up(db: Session, pending: Pending, *, role: UserRole, ip: str) -> FinishResult:
    if pending.kind is not PendingKind.SIGN_UP:
        return FinishResult(FinishOutcome.EXPIRED)
    if role is UserRole.ADMIN:  # the request model already refuses it
        raise ValueError("admins are never self-registered")
    now = utcnow()
    user = User(
        email=pending.email,
        password_hash=None,
        role=role,
        consented_at=now,
        email_verified_at=now,  # Google verified the address
    )
    db.add(user)
    try:
        db.flush()
        db.add(
            ExternalIdentity(
                user_id=user.id,
                provider=IdentityProvider.GOOGLE,
                subject=pending.subject,
                email=pending.email,
                last_used_at=now,
            )
        )
        db.flush()
    except IntegrityError:  # the email was registered, or the Google account linked, meanwhile
        db.rollback()
        return FinishResult(FinishOutcome.EMAIL_TAKEN)
    record_event(
        db,
        AuditEvent.REGISTERED,
        actor_user_id=user.id,
        details={"role": role.value, "method": "google", "ip": ip},
    )
    record_event(
        db,
        AuditEvent.LOGIN_SUCCEEDED,
        actor_user_id=user.id,
        details={"ip": ip, "method": "google"},
    )
    db.commit()
    return FinishResult(FinishOutcome.SUCCESS, user_id=user.id)

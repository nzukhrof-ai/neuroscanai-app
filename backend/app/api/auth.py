"""/auth endpoints: register, confirm email, resend the link, sign in.

Sign-in here checks the password only. Session cookies are added in M1 commit 3.
"""

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import (
    ClientIpDep,
    DbDep,
    LimiterDep,
    MailerDep,
    RedisDep,
    SettingsDep,
    SleepDep,
)
from app.core.mailer import OutgoingEmail, send_quietly
from app.core.rate_limit import Limit, RateLimiter, email_subject
from app.models import User, UserRole
from app.schemas.auth import (
    LoginIn,
    MessageOut,
    RegisterIn,
    ResendVerificationIn,
    UserOut,
    VerifyEmailIn,
)
from app.services import accounts
from app.services.accounts import LoginOutcome, UnknownEmailFailures

router = APIRouter(prefix="/auth", tags=["auth"])

# Per-IP and per-account limits (SECURITY.md section 10). Numbers in docs/decisions.md (D20).
REGISTER_PER_IP = Limit("register-ip", 10, 60 * 60)
RESEND_PER_IP = Limit("resend-ip", 10, 60 * 60)
VERIFY_PER_IP = Limit("verify-ip", 30, 15 * 60)
LOGIN_PER_IP = Limit("login-ip", 50, 15 * 60)
LOGIN_PER_EMAIL = Limit("login-email", 20, 15 * 60)

CHECK_EMAIL = "Check your email. If the address can be used, we sent a link to it."
WRONG_CREDENTIALS = "Email or password is incorrect."
LOCKED = "Too many failed sign-in attempts. Try again later, or reset your password."
NOT_VERIFIED = "Confirm your email address before signing in. You can ask for a new link."
BAD_LINK = "This link is invalid or has expired. Ask for a new one."
EMAIL_CONFIRMED = "Email address confirmed. You can sign in now."


def _send_later(
    background: BackgroundTasks, mailer: MailerDep, emails: list[OutgoingEmail]
) -> None:
    for email in emails:
        background.add_task(send_quietly, mailer, email)


@router.post("/register", status_code=status.HTTP_202_ACCEPTED)
def register(
    body: RegisterIn,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> MessageOut:
    """Same reply whether or not the email already has an account."""
    limiter.hit(REGISTER_PER_IP, ip)
    emails = accounts.register(
        db,
        limiter,
        email=body.email,
        password=body.password,
        role=UserRole(body.role),
        origin=settings.cors_origin,
        ip=ip,
    )
    _send_later(background, mailer, emails)
    return MessageOut(message=CHECK_EMAIL)


@router.post("/verify-email")
def verify_email(
    body: VerifyEmailIn, db: DbDep, limiter: LimiterDep, ip: ClientIpDep
) -> MessageOut:
    limiter.hit(VERIFY_PER_IP, ip)
    if not accounts.verify_email(db, token=body.token, ip=ip):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=BAD_LINK)
    return MessageOut(message=EMAIL_CONFIRMED)


@router.post("/resend-verification", status_code=status.HTTP_202_ACCEPTED)
def resend_verification(
    body: ResendVerificationIn,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> MessageOut:
    """Same reply whether or not the email has an account, or is already confirmed."""
    limiter.hit(RESEND_PER_IP, ip)
    emails = accounts.resend_verification(
        db, limiter, email=body.email, origin=settings.cors_origin
    )
    _send_later(background, mailer, emails)
    return MessageOut(message=CHECK_EMAIL)


def _login_limits(limiter: RateLimiter, ip: str, email: str) -> None:
    limiter.hit(LOGIN_PER_IP, ip)
    limiter.hit(LOGIN_PER_EMAIL, email_subject(email))


@router.post("/login", response_model=UserOut)
async def login(
    body: LoginIn,
    background: BackgroundTasks,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    sleep: SleepDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> UserOut | JSONResponse:
    """Async so the wait after repeated failures does not hold a worker thread.

    Database, Redis and Argon2 work runs in the thread pool. The wait happens before the
    password is checked, so a right and a wrong password take equally long.
    """
    unknown = UnknownEmailFailures(redis)
    await run_in_threadpool(_login_limits, limiter, ip, body.email)
    gate = await run_in_threadpool(accounts.login_gate, db, unknown, body.email)
    if gate.delay_seconds and not gate.locked_for_seconds:
        await sleep(gate.delay_seconds)

    result = await run_in_threadpool(
        lambda: accounts.attempt_login(
            db,
            unknown,
            email=body.email,
            password=body.password,
            ip=ip,
            origin=settings.cors_origin,
        )
    )
    _send_later(background, mailer, result.emails)

    # Failures are returned, not raised: FastAPI drops background tasks (here, the
    # "account locked" email) when a route raises.
    if result.outcome is LoginOutcome.LOCKED:
        return _error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            LOCKED,
            background,
            headers={"Retry-After": str(result.retry_after)},
        )
    if result.outcome is LoginOutcome.WRONG_CREDENTIALS:
        return _error(status.HTTP_401_UNAUTHORIZED, WRONG_CREDENTIALS, background)
    if result.outcome is LoginOutcome.EMAIL_NOT_VERIFIED:
        return _error(status.HTTP_403_FORBIDDEN, NOT_VERIFIED, background)

    user = await run_in_threadpool(db.get, User, result.user_id)
    return UserOut.model_validate(user)


def _error(
    status_code: int,
    detail: str,
    background: BackgroundTasks,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """An error reply that still runs the queued emails after it is sent."""
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail},
        headers=headers,
        background=background,
    )

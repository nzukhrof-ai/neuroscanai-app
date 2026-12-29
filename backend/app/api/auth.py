"""/auth endpoints: register, confirm email, resend the link, sign in, sessions, sign out.

Every POST needs the CSRF header (app/api/csrf.py); get a token from GET /auth/csrf first.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.cookies import (
    ACCESS_COOKIE,
    DEVICE_COOKIE,
    LOGIN_CODE_COOKIE,
    REFRESH_COOKIE,
    clear_login_code_cookie,
    clear_session_cookies,
    set_csrf_cookie,
    set_device_cookie,
    set_login_code_cookie,
    set_session_cookies,
)
from app.api.deps import (
    CipherDep,
    ClientIpDep,
    CurrentSessionDep,
    DbDep,
    LimiterDep,
    MailerDep,
    RedisDep,
    SettingsDep,
    SleepDep,
)
from app.core.mailer import OutgoingEmail, send_quietly
from app.core.rate_limit import Limit, RateLimiter, email_subject
from app.core.tokens import new_csrf_token, read_access_token
from app.models import User, UserRole
from app.schemas.auth import (
    CodeRequiredOut,
    CsrfOut,
    LoginCodeIn,
    LoginIn,
    MessageOut,
    PasswordResetConfirmIn,
    PasswordResetRequestIn,
    RegisterIn,
    ResendVerificationIn,
    UserOut,
    VerifyEmailIn,
)
from app.services import accounts, password_reset, sessions, two_factor
from app.services.accounts import LoginOutcome, UnknownEmailFailures
from app.services.password_reset import ResetOutcome
from app.services.two_factor import CHALLENGE_TTL_SECONDS, CodeOutcome, LoginChallenges

router = APIRouter(prefix="/auth", tags=["auth"])

# Per-IP and per-account limits (SECURITY.md section 10). Numbers in docs/decisions.md (D20).
REGISTER_PER_IP = Limit("register-ip", 10, 60 * 60)
RESEND_PER_IP = Limit("resend-ip", 10, 60 * 60)
VERIFY_PER_IP = Limit("verify-ip", 30, 15 * 60)
LOGIN_PER_IP = Limit("login-ip", 50, 15 * 60)
LOGIN_PER_EMAIL = Limit("login-email", 20, 15 * 60)
# A browser refreshes about every 15 minutes; this allows many users behind one address.
REFRESH_PER_IP = Limit("refresh-ip", 300, 15 * 60)
RESET_REQUEST_PER_IP = Limit("reset-request-ip", 10, 60 * 60)
RESET_CONFIRM_PER_IP = Limit("reset-confirm-ip", 30, 15 * 60)
# Second sign-in step. Guessing is limited mainly by the lockout and 5 tries per challenge.
LOGIN_CODE_PER_IP = Limit("login-code-ip", 50, 15 * 60)

SESSION_ENDED = "Your session has ended. Sign in again."
# A message, not a secret: the S105/B105 markers mark the line as reviewed.
PASSWORD_CHANGED = "Password changed. Sign in with your new password."  # noqa: S105  # nosec B105

CHECK_EMAIL = "Check your email. If the address can be used, we sent a link to it."
WRONG_CREDENTIALS = "Email or password is incorrect."
LOCKED = "Too many failed sign-in attempts. Try again later, or reset your password."
NOT_VERIFIED = "Confirm your email address before signing in. You can ask for a new link."
BAD_LINK = "This link is invalid or has expired. Ask for a new one."
EMAIL_CONFIRMED = "Email address confirmed. You can sign in now."
CODE_REQUIRED = "Enter the 6-digit code from your authenticator app, or a recovery code."
WRONG_CODE = "The code is incorrect. Check the time on your phone and try again."
SIGN_IN_AGAIN = "The sign-in has expired. Sign in again with your email and password."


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


@router.post(
    "/login",
    response_model=UserOut,
    responses={202: {"model": CodeRequiredOut, "description": "Password right; code needed"}},
)
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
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

    if result.user_id is None:  # SUCCESS and CODE_REQUIRED always carry the user
        raise RuntimeError("login succeeded without a user id")
    user_id = result.user_id

    if result.outcome is LoginOutcome.CODE_REQUIRED and not await run_in_threadpool(
        remembered_device, request, db, settings, user_id, ip
    ):
        raw = await run_in_threadpool(code_challenge_for, db, redis, user_id)
        return code_required_response(raw, background)

    return await run_in_threadpool(open_session, request, response, db, settings, user_id)


def remembered_device(
    request: Request, db: DbDep, settings: SettingsDep, user_id: uuid.UUID, ip: str
) -> bool:
    """The password (or Google) step is done: does this browser skip the code (D252)?"""
    return two_factor.sign_in_remembered(
        db,
        user_id,
        cookie=request.cookies.get(DEVICE_COOKIE),
        secret=settings.session_secret.get_secret_value(),
        ip=ip,
    )


def code_challenge_for(db: DbDep, redis: RedisDep, user_id: uuid.UUID) -> str:
    """Password (or Google) step done and the account has 2FA: a challenge for the code step."""
    user = db.get(User, user_id)
    if user is None:
        raise RuntimeError("user disappeared during sign-in")
    raw = LoginChallenges(redis).create(user)
    db.rollback()
    return raw


def code_required_response(raw: str, background: BackgroundTasks) -> JSONResponse:
    needs_code = JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content=CodeRequiredOut(detail=CODE_REQUIRED).model_dump(),
        background=background,
    )
    set_login_code_cookie(needs_code, raw, CHALLENGE_TTL_SECONDS)
    return needs_code


def open_session(
    request: Request, response: Response, db: DbDep, settings: SettingsDep, user_id: uuid.UUID
) -> UserOut:
    """Start a session for a fully signed-in user and set its cookies on `response`."""
    issued = sessions.start_session(
        db,
        user_id=user_id,
        user_agent=request.headers.get("user-agent"),
        secret=settings.session_secret.get_secret_value(),
    )
    set_session_cookies(response, issued)
    return UserOut.model_validate(db.get(User, user_id))


@router.post("/login/2fa", response_model=UserOut)
async def login_code(
    body: LoginCodeIn,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    cipher: CipherDep,
    sleep: SleepDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> UserOut | JSONResponse:
    """Second sign-in step: a code from the app or a recovery code, with the challenge cookie.

    Same wait and lockout as passwords. After 5 wrong codes, or when the account locks, the
    challenge ends and the user starts again with the password.
    """
    await run_in_threadpool(limiter.hit, LOGIN_CODE_PER_IP, ip)
    raw = request.cookies.get(LOGIN_CODE_COOKIE) or ""
    challenges = LoginChallenges(redis)
    gate = await run_in_threadpool(two_factor.code_gate, db, challenges, raw)
    if gate is not None and gate.delay_seconds and not gate.locked_for_seconds:
        await sleep(gate.delay_seconds)

    result = await run_in_threadpool(
        lambda: two_factor.complete_login(
            db,
            cipher,
            challenges,
            raw_challenge=raw,
            code=body.code,
            ip=ip,
            origin=settings.cors_origin,
            remember_with=(
                settings.session_secret.get_secret_value() if body.remember_device else None
            ),
        )
    )
    _send_later(background, mailer, result.emails)

    failed: JSONResponse | None = None
    if result.outcome is CodeOutcome.EXPIRED:
        failed = _error(status.HTTP_401_UNAUTHORIZED, SIGN_IN_AGAIN, background)
    elif result.outcome is CodeOutcome.LOCKED:
        failed = _error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            LOCKED,
            background,
            headers={"Retry-After": str(result.retry_after)},
        )
    elif result.outcome is CodeOutcome.WRONG_CODE:
        detail = SIGN_IN_AGAIN if result.challenge_ended else WRONG_CODE
        failed = _error(status.HTTP_401_UNAUTHORIZED, detail, background)
    if failed is not None:
        if result.challenge_ended:
            clear_login_code_cookie(failed)
        return failed

    if result.user_id is None:
        raise RuntimeError("code accepted without a user id")
    clear_login_code_cookie(response)
    if result.device_cookie is not None:
        set_device_cookie(response, result.device_cookie)
    user_id = result.user_id
    return await run_in_threadpool(open_session, request, response, db, settings, user_id)


@router.post("/refresh", status_code=status.HTTP_204_NO_CONTENT)
def refresh(
    request: Request, db: DbDep, limiter: LimiterDep, settings: SettingsDep, ip: ClientIpDep
) -> Response:
    """Swap the refresh cookie for new session cookies. Any failure clears the cookies."""
    limiter.hit(REFRESH_PER_IP, ip)
    raw = request.cookies.get(REFRESH_COOKIE)
    issued = (
        sessions.rotate(
            db,
            raw=raw,
            user_agent=request.headers.get("user-agent"),
            ip=ip,
            secret=settings.session_secret.get_secret_value(),
        )
        if raw
        else None
    )
    if issued is None:
        failed = JSONResponse(status_code=401, content={"detail": SESSION_ENDED})
        clear_session_cookies(failed)
        return failed
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    set_session_cookies(response, issued)
    return response


@router.post("/activity", status_code=status.HTTP_204_NO_CONTENT)
def activity(current: CurrentSessionDep, db: DbDep) -> Response:
    """The user did something: the page calls this at most once a minute (D251)."""
    sessions.mark_active(db, session_id=current.session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, db: DbDep, settings: SettingsDep, ip: ClientIpDep) -> Response:
    """End this session on the server and clear the cookies. Safe to call when signed out."""
    raw = request.cookies.get(REFRESH_COOKIE)
    access = request.cookies.get(ACCESS_COOKIE)
    if raw:
        sessions.end_session_by_refresh_token(db, raw=raw, ip=ip)
    elif access:
        claims = read_access_token(access, secret=settings.session_secret.get_secret_value())
        if claims is not None:
            sessions.end_session(db, user_id=claims.user_id, session_id=claims.session_id, ip=ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response)
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(current: CurrentSessionDep, db: DbDep, ip: ClientIpDep) -> Response:
    """Sign out of all devices, this one included."""
    sessions.end_all_sessions(db, user_id=current.user.id, ip=ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(response)
    return response


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
def password_reset_request(
    body: PasswordResetRequestIn,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> MessageOut:
    """Works while the account is locked. Same reply whether or not the email has an account."""
    limiter.hit(RESET_REQUEST_PER_IP, ip)
    emails = password_reset.request_reset(
        db, limiter, email=body.email, origin=settings.cors_origin, ip=ip
    )
    _send_later(background, mailer, emails)
    return MessageOut(message=CHECK_EMAIL)


@router.post("/password-reset/confirm", response_model=MessageOut)
def password_reset_confirm(
    body: PasswordResetConfirmIn,
    background: BackgroundTasks,
    db: DbDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> MessageOut | JSONResponse:
    limiter.hit(RESET_CONFIRM_PER_IP, ip)
    result = password_reset.complete_reset(
        db, token=body.token, password=body.password, ip=ip, origin=settings.cors_origin
    )
    if result.outcome is ResetOutcome.BAD_LINK:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=BAD_LINK)
    if result.outcome is ResetOutcome.WEAK_PASSWORD:
        # Same shape as FastAPI's own validation errors, so the page handles both alike.
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {
                        "loc": ["body", "password"],
                        "msg": " ".join(result.problems),
                        "type": "value_error",
                    }
                ]
            },
        )
    _send_later(background, mailer, result.emails)
    response = JSONResponse(
        content=MessageOut(message=PASSWORD_CHANGED).model_dump(), background=background
    )
    clear_session_cookies(response)  # every session was ended, this browser's included
    return response


@router.get("/me")
def me(current: CurrentSessionDep) -> UserOut:
    return UserOut.model_validate(current.user)


@router.get("/csrf")
def csrf(response: Response, settings: SettingsDep) -> CsrfOut:
    """A CSRF token, also set as a cookie. Send it back in the X-CSRF-Token header."""
    token = new_csrf_token(secret=settings.session_secret.get_secret_value())
    set_csrf_cookie(response, token)
    return CsrfOut(csrf_token=token)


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

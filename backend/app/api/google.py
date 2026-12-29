"""/auth/google: Sign in with Google (rules in app/services/google_sign_in.py).

The browser goes to GET /auth/google/start (a normal link or button, a full page load), comes back
from Google to GET /auth/google/callback, and is sent on to a frontend page:
  /                         signed in
  /sign-in/code             the account has 2FA: enter a code (POST /auth/login/2fa)
  /sign-in/google/link      an account with this email exists: enter its password (POST /link)
  /sign-up/google           new: consent and role (POST /sign-up)
  /sign-in?error=<code>     google_cancelled, google_expired, google_failed,
                            google_email_not_verified, google_other_account, google_cannot_link
Every reply about what went wrong is a fixed code: nothing from Google is shown to the user.
"""

import logging
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse

from app.api.auth import (
    LOCKED,
    REGISTER_PER_IP,
    code_challenge_for,
    code_required_response,
    open_session,
    remembered_device,
)
from app.api.cookies import (
    GOOGLE_FLOW_COOKIE,
    GOOGLE_PENDING_COOKIE,
    clear_google_flow_cookie,
    clear_google_pending_cookie,
    set_google_flow_cookie,
    set_google_pending_cookie,
    set_login_code_cookie,
)
from app.api.deps import (
    ClientIpDep,
    DbDep,
    GoogleDep,
    LimiterDep,
    MailerDep,
    RedisDep,
    SettingsDep,
)
from app.core.google_oidc import GoogleError
from app.core.mailer import send_quietly
from app.core.rate_limit import Limit, email_subject
from app.models import UserRole
from app.schemas.auth import GoogleLinkIn, GooglePendingOut, GoogleSignUpIn, UserOut
from app.services import google_sign_in
from app.services.google_sign_in import (
    FLOW_TTL_SECONDS,
    PENDING_TTL_SECONDS,
    Decision,
    FinishOutcome,
    GoogleFlows,
    PendingKind,
    PendingSteps,
)
from app.services.two_factor import CHALLENGE_TTL_SECONDS

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/google", tags=["google"])

GOOGLE_START_PER_IP = Limit("google-start-ip", 30, 15 * 60)
GOOGLE_CALLBACK_PER_IP = Limit("google-callback-ip", 30, 15 * 60)
GOOGLE_LINK_PER_IP = Limit("google-link-ip", 30, 15 * 60)
GOOGLE_LINK_PER_EMAIL = Limit("google-link-email", 20, 15 * 60)

NOT_SET_UP = "Sign in with Google is not set up on this server."
START_AGAIN = "This step has expired. Start again with Sign in with Google."
WRONG_PASSWORD = "Password is incorrect."  # noqa: S105  # nosec B105
EMAIL_TAKEN = "An account with this email address was just created. Sign in instead."

_ERROR_CODES = {
    Decision.EMAIL_NOT_VERIFIED: "google_email_not_verified",
    Decision.OTHER_GOOGLE_ACCOUNT: "google_other_account",
    Decision.CANNOT_LINK: "google_cannot_link",
}


def _to_frontend(settings: SettingsDep, path: str, **query: str) -> RedirectResponse:
    url = settings.cors_origin + path + (f"?{urlencode(query)}" if query else "")
    # 303: the browser follows with a GET whatever the original method was.
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


def _fail(settings: SettingsDep, code: str) -> RedirectResponse:
    response = _to_frontend(settings, "/sign-in", error=code)
    clear_google_flow_cookie(response)
    return response


@router.get("/start")
def start(
    google: GoogleDep,
    redis: RedisDep,
    limiter: LimiterDep,
    ip: ClientIpDep,
) -> Response:
    """Send the browser to Google. Open as a page (link or button), not with fetch."""
    if google is None:
        return JSONResponse(status_code=404, content={"detail": NOT_SET_UP})
    limiter.hit(GOOGLE_START_PER_IP, ip)
    flow = GoogleFlows(redis).start()
    response = RedirectResponse(
        google.authorization_url(
            state=flow.state, nonce=flow.nonce, code_verifier=flow.code_verifier
        ),
        status_code=status.HTTP_303_SEE_OTHER,
    )
    set_google_flow_cookie(response, flow.browser_binding, FLOW_TTL_SECONDS)
    return response


@router.get("/callback")
def callback(
    request: Request,
    google: GoogleDep,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
    settings: SettingsDep,
    ip: ClientIpDep,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=200)] = None,
    error: Annotated[str | None, Query(max_length=200)] = None,
) -> Response:
    if google is None:
        return JSONResponse(status_code=404, content={"detail": NOT_SET_UP})
    limiter.hit(GOOGLE_CALLBACK_PER_IP, ip)
    secrets_ = GoogleFlows(redis).take(
        state=state or "", browser_binding=request.cookies.get(GOOGLE_FLOW_COOKIE, "")
    )
    if secrets_ is None:
        return _fail(settings, "google_expired")
    if error or not code:
        # The person pressed cancel, or Google refused (error=access_denied and others).
        return _fail(settings, "google_cancelled")
    try:
        id_token = google.exchange_code(code=code, code_verifier=secrets_.code_verifier)
        identity = google.verify_id_token(id_token, nonce=secrets_.nonce)
    except GoogleError as exc:
        logger.warning("Sign in with Google failed: %s", exc)
        return _fail(settings, "google_failed")

    result = google_sign_in.decide(db, identity, ip=ip)
    if result.decision in _ERROR_CODES:
        return _fail(settings, _ERROR_CODES[result.decision])

    if result.pending is not None:
        raw = PendingSteps(redis).create(result.pending)
        path = (
            "/sign-in/google/link" if result.pending.kind is PendingKind.LINK else "/sign-up/google"
        )
        response = _to_frontend(settings, path)
        set_google_pending_cookie(response, raw, PENDING_TTL_SECONDS)
        clear_google_flow_cookie(response)
        return response

    if result.user_id is None:
        raise RuntimeError("Google sign-in decided without a user")
    if result.needs_code and not remembered_device(request, db, settings, result.user_id, ip):
        challenge = code_challenge_for(db, redis, result.user_id)
        response = _to_frontend(settings, "/sign-in/code")
        set_login_code_cookie(response, challenge, CHALLENGE_TTL_SECONDS)
    else:
        response = _to_frontend(settings, "/")
        open_session(request, response, db, settings, result.user_id)
    clear_google_flow_cookie(response)
    return response


def _pending(request: Request, redis: RedisDep) -> tuple[str, google_sign_in.Pending | None]:
    raw = request.cookies.get(GOOGLE_PENDING_COOKIE, "")
    return raw, PendingSteps(redis).get(raw)


def _expired() -> JSONResponse:
    response = JSONResponse(status_code=401, content={"detail": START_AGAIN})
    clear_google_pending_cookie(response)
    return response


@router.get("/pending", response_model=GooglePendingOut)
def pending(request: Request, redis: RedisDep) -> GooglePendingOut | JSONResponse:
    """For the link and sign-up pages: which step, and the Google email address to show."""
    _, step = _pending(request, redis)
    if step is None:
        return _expired()
    return GooglePendingOut(kind=step.kind.value, email=step.email)


@router.post("/link", response_model=UserOut)
def link(
    body: GoogleLinkIn,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
    mailer: MailerDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> UserOut | JSONResponse:
    """Link Google to the existing account with this email: its password, once."""
    limiter.hit(GOOGLE_LINK_PER_IP, ip)
    raw, step = _pending(request, redis)
    if step is None or step.kind is not PendingKind.LINK:
        return _expired()
    limiter.hit(GOOGLE_LINK_PER_EMAIL, email_subject(step.email))
    result = google_sign_in.finish_link(
        db, step, password=body.password, ip=ip, origin=settings.cors_origin
    )
    for email in result.emails:
        background.add_task(send_quietly, mailer, email)

    if result.outcome is FinishOutcome.EXPIRED:
        PendingSteps(redis).delete(raw)
        return _expired()
    if result.outcome is FinishOutcome.LOCKED:
        return JSONResponse(
            status_code=429,
            content={"detail": LOCKED},
            headers={"Retry-After": str(result.retry_after)},
            background=background,
        )
    if result.outcome is FinishOutcome.WRONG_PASSWORD:
        return JSONResponse(
            status_code=401, content={"detail": WRONG_PASSWORD}, background=background
        )

    PendingSteps(redis).delete(raw)
    if result.user_id is None:
        raise RuntimeError("link succeeded without a user")
    if result.outcome is FinishOutcome.CODE_REQUIRED and not remembered_device(
        request, db, settings, result.user_id, ip
    ):
        needs_code = code_required_response(
            code_challenge_for(db, redis, result.user_id), background
        )
        clear_google_pending_cookie(needs_code)
        return needs_code
    clear_google_pending_cookie(response)
    return open_session(request, response, db, settings, result.user_id)


@router.post("/sign-up", response_model=UserOut)
def sign_up(
    body: GoogleSignUpIn,
    request: Request,
    response: Response,
    db: DbDep,
    redis: RedisDep,
    limiter: LimiterDep,
    settings: SettingsDep,
    ip: ClientIpDep,
) -> UserOut | JSONResponse:
    """Finish a new account from Google: consent to the privacy notice and choose the role."""
    limiter.hit(REGISTER_PER_IP, ip)
    raw, step = _pending(request, redis)
    if step is None or step.kind is not PendingKind.SIGN_UP:
        return _expired()
    result = google_sign_in.finish_sign_up(db, step, role=UserRole(body.role), ip=ip)
    PendingSteps(redis).delete(raw)
    if result.outcome is FinishOutcome.EMAIL_TAKEN:
        taken = JSONResponse(status_code=409, content={"detail": EMAIL_TAKEN})
        clear_google_pending_cookie(taken)
        return taken
    if result.user_id is None:
        raise RuntimeError("sign-up succeeded without a user")
    clear_google_pending_cookie(response)
    return open_session(request, response, db, settings, result.user_id)

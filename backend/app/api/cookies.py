"""Session and CSRF cookies (SECURITY.md section 4).

All are Secure and SameSite=Strict (two are Lax, see below); the session cookies are also HttpOnly,
so page scripts cannot read them. "__Host-" cookies are bound to this exact host and path "/" (no
subdomain can set them).
The refresh cookie is sent only to /auth, the only place it is needed ("__Secure-" because
"__Host-" requires path "/").
"""

from fastapi import Response

from app.core.time import utcnow
from app.core.tokens import ACCESS_TOKEN_TTL
from app.services.sessions import REFRESH_TOKEN_TTL, IssuedTokens
from app.services.trusted_devices import DEVICE_TTL

ACCESS_COOKIE = "__Host-ns_access"
REFRESH_COOKIE = "__Secure-ns_refresh"
CSRF_COOKIE = "__Host-ns_csrf"
CSRF_HEADER = "X-CSRF-Token"
# Between the password step and the code step of a sign-in with 2FA (5 minutes, single use).
LOGIN_CODE_COOKIE = "__Host-ns_login_code"
# Sign in with Google. The flow cookie binds Google's answer to the browser that started the
# sign-in; it must be SameSite=Lax because Google sends the browser back with a cross-site
# navigation, which does not carry Strict cookies. It holds only a random value.
GOOGLE_FLOW_COOKIE = "__Host-ns_google_flow"
GOOGLE_FLOW_PATH = "/"
# The "link with password" or "finish sign-up" step after Google (Strict: read by the page's fetch).
GOOGLE_PENDING_COOKIE = "__Host-ns_google_pending"
# "Remember this device for 30 days" (D252). Lax for the same reason as the Google flow cookie: the
# callback decides whether to ask for the code. It never signs anybody in by itself.
DEVICE_COOKIE = "__Host-ns_device"
REFRESH_PATH = "/auth"
CSRF_TTL_SECONDS = int(REFRESH_TOKEN_TTL.total_seconds())


def set_session_cookies(response: Response, issued: IssuedTokens) -> None:
    response.set_cookie(
        ACCESS_COOKIE,
        issued.access_token,
        max_age=int(ACCESS_TOKEN_TTL.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    # The cookie lives as long as the token: 7 days, or less near the 30-day session limit.
    refresh_seconds = round((issued.refresh_expires_at - utcnow()).total_seconds())
    response.set_cookie(
        REFRESH_COOKIE,
        issued.refresh_token,
        max_age=max(refresh_seconds, 0),
        path=REFRESH_PATH,
        secure=True,
        httponly=True,
        samesite="strict",
    )


def set_csrf_cookie(response: Response, token: str) -> None:
    # Readable by the page (not HttpOnly): the page copies it into the X-CSRF-Token header.
    response.set_cookie(
        CSRF_COOKIE,
        token,
        max_age=CSRF_TTL_SECONDS,
        path="/",
        secure=True,
        httponly=False,
        samesite="strict",
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    response.delete_cookie(
        REFRESH_COOKIE, path=REFRESH_PATH, secure=True, httponly=True, samesite="strict"
    )


def set_login_code_cookie(response: Response, raw: str, max_age: int) -> None:
    response.set_cookie(
        LOGIN_CODE_COOKIE,
        raw,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_login_code_cookie(response: Response) -> None:
    response.delete_cookie(
        LOGIN_CODE_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
    )


def set_google_flow_cookie(response: Response, raw: str, max_age: int) -> None:
    response.set_cookie(
        GOOGLE_FLOW_COOKIE,
        raw,
        max_age=max_age,
        path=GOOGLE_FLOW_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_google_flow_cookie(response: Response) -> None:
    response.delete_cookie(
        GOOGLE_FLOW_COOKIE, path=GOOGLE_FLOW_PATH, secure=True, httponly=True, samesite="lax"
    )


def set_google_pending_cookie(response: Response, raw: str, max_age: int) -> None:
    response.set_cookie(
        GOOGLE_PENDING_COOKIE,
        raw,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def clear_google_pending_cookie(response: Response) -> None:
    response.delete_cookie(
        GOOGLE_PENDING_COOKIE, path="/", secure=True, httponly=True, samesite="strict"
    )


def set_device_cookie(response: Response, value: str) -> None:
    response.set_cookie(
        DEVICE_COOKIE,
        value,
        max_age=int(DEVICE_TTL.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def clear_device_cookie(response: Response) -> None:
    response.delete_cookie(DEVICE_COOKIE, path="/", secure=True, httponly=True, samesite="lax")

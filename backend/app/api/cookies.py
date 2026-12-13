"""Session and CSRF cookies (SECURITY.md section 4).

All are Secure and SameSite=Strict; the session cookies are also HttpOnly, so page scripts cannot
read them. "__Host-" cookies are bound to this exact host and path "/" (no subdomain can set them).
The refresh cookie is sent only to /auth, the only place it is needed ("__Secure-" because
"__Host-" requires path "/").
"""

from fastapi import Response

from app.core.time import utcnow
from app.core.tokens import ACCESS_TOKEN_TTL
from app.services.sessions import REFRESH_TOKEN_TTL, IssuedTokens

ACCESS_COOKIE = "__Host-ns_access"
REFRESH_COOKIE = "__Secure-ns_refresh"
CSRF_COOKIE = "__Host-ns_csrf"
CSRF_HEADER = "X-CSRF-Token"
# Between the password step and the code step of a sign-in with 2FA (5 minutes, single use).
LOGIN_CODE_COOKIE = "__Host-ns_login_code"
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

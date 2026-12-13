"""CSRF check on every state-changing request (SECURITY.md section 4).

Every POST, PUT, PATCH and DELETE must carry the X-CSRF-Token header with the same value as the
CSRF cookie, and the value must carry our signature. That includes register and login (login CSRF:
another site signing the browser in to an attacker's account). The page gets a token from
GET /auth/csrf first.
"""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.api.cookies import CSRF_COOKIE, CSRF_HEADER
from app.core.tokens import csrf_token_valid

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_FAILED = "Missing or invalid security token. Reload the page and try again."


def add_csrf_protection(app: FastAPI, *, secret: str) -> None:
    @app.middleware("http")
    async def require_csrf_token(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.method not in SAFE_METHODS and not csrf_token_valid(
            request.cookies.get(CSRF_COOKIE), request.headers.get(CSRF_HEADER), secret=secret
        ):
            return JSONResponse(status_code=403, content={"detail": CSRF_FAILED})
        return await call_next(request)

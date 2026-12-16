"""CSRF check on every state-changing request (SECURITY.md section 4).

Every POST, PUT, PATCH and DELETE must carry the X-CSRF-Token header with the same value as the
CSRF cookie, and the value must carry our signature. That includes register and login (login CSRF:
another site signing the browser in to an attacker's account). The page gets a token from
GET /auth/csrf first.

Plain ASGI, not `@app.middleware("http")`: that wrapper ends a reply normally when its body fails
halfway, so a broken-off download would look complete (D122).
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.api.cookies import CSRF_COOKIE, CSRF_HEADER
from app.core.tokens import csrf_token_valid

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_FAILED = "Missing or invalid security token. Reload the page and try again."


class CsrfMiddleware:
    def __init__(self, app: ASGIApp, *, secret: str) -> None:
        self.app = app
        self._secret = secret

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            request = Request(scope)
            if not csrf_token_valid(
                request.cookies.get(CSRF_COOKIE),
                request.headers.get(CSRF_HEADER),
                secret=self._secret,
            ):
                refusal = JSONResponse(status_code=403, content={"detail": CSRF_FAILED})
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


def add_csrf_protection(app: FastAPI, *, secret: str) -> None:
    app.add_middleware(CsrfMiddleware, secret=secret)

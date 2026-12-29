"""Browser-protection headers on every API response (SECURITY.md section 7).

The API only returns JSON, so its Content-Security-Policy allows nothing at all. The development API
docs page (/docs, never in production) loads its scripts from a CDN, so it is left without CSP.
HSTS (always use HTTPS) is sent in production only: on localhost it would force every other local
port onto HTTPS too (D35). Pages and API share one address, so it covers the pages as well. The
page's own CSP with nonces belongs to the frontend (M4).

Plain ASGI, not `@app.middleware("http")`, for the reason given in app/api/csrf.py.
"""

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-site",
    # Auth replies and user data must never be stored by a browser or proxy cache.
    "Cache-Control": "no-store",
}
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HSTS = "max-age=31536000"  # one year
_DOCS_PATHS = ("/docs", "/openapi.json")


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, https_only: bool = False) -> None:
        self.app = app
        self._headers = API_HEADERS | ({"Strict-Transport-Security": HSTS} if https_only else {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers.setdefault(name, value)
                if not scope["path"].startswith(_DOCS_PATHS):
                    headers.setdefault("Content-Security-Policy", API_CSP)
            await send(message)

        await self.app(scope, receive, send_with_headers)


def add_security_headers(app: FastAPI, *, https_only: bool) -> None:
    app.add_middleware(SecurityHeadersMiddleware, https_only=https_only)

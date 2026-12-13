"""Browser-protection headers on every API response (SECURITY.md section 7).

The API only returns JSON, so its Content-Security-Policy allows nothing at all. The development API
docs page (/docs, never in production) loads its scripts from a CDN, so it is left without CSP.
HSTS is set by Caddy, because it only means something over HTTPS. The page's own CSP with nonces
belongs to the frontend (M4).
"""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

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
_DOCS_PATHS = ("/docs", "/openapi.json")


def add_security_headers(app: FastAPI) -> None:
    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        for name, value in API_HEADERS.items():
            response.headers.setdefault(name, value)
        if not request.url.path.startswith(_DOCS_PATHS):
            response.headers.setdefault("Content-Security-Policy", API_CSP)
        return response

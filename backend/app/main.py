"""NeuroScanAI API entry point.

Run locally:
  uv run uvicorn app.main:create_app --factory --reload --no-proxy-headers --no-server-header
(The app is built on start-up, not on import, so importing this module never needs a .env.
--no-proxy-headers: the app decides itself which proxy to believe; see app/core/client_ip.py.
--no-server-header: no "server: uvicorn" header telling attackers what runs here.)
"""

import httpx2
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.account import name_router
from app.api.account import router as account_router
from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.benchmarks import router as benchmarks_router
from app.api.body_limit import add_body_limit
from app.api.csrf import add_csrf_protection
from app.api.google import router as google_router
from app.api.owner_check import OwnerNotConfirmedError, owner_not_confirmed
from app.api.patient_details import router as patient_details_router
from app.api.report_review import router as report_review_router
from app.api.reports import router as reports_router
from app.api.scans import router as scans_router
from app.api.security_headers import add_security_headers
from app.api.two_factor import router as two_factor_router
from app.core import passwords
from app.core.access_log import hide_queries
from app.core.config import Settings, get_settings
from app.core.google_oidc import HTTP_TIMEOUT_SECONDS, GoogleClient
from app.core.permissions import PermissionDeniedError
from app.core.rate_limit import RateLimitedError, RedisUnavailableError


async def _rate_limited(_request: Request, exc: Exception) -> JSONResponse:
    retry_after = exc.retry_after if isinstance(exc, RateLimitedError) else 60
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests."},
        headers={"Retry-After": str(retry_after)},
    )


async def _permission_denied(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": str(exc)})


async def _redis_unavailable(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "The service is temporarily unavailable. Try again in a minute."},
        headers={"Retry-After": "60"},
    )


def _google_client(settings: Settings) -> GoogleClient | None:
    if not settings.google_enabled:
        return None
    return GoogleClient(
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret.get_secret_value(),
        redirect_uri=str(settings.google_redirect_uri),
        http=httpx2.Client(timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=False),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    is_prod = settings.app_env == "production"

    app = FastAPI(
        title="NeuroScanAI API",
        version="0.1.0",
        # Interactive API docs only outside production.
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.state.settings = settings
    app.state.google = _google_client(settings)

    # Added before CORS so CORS wraps it: a refused request still gets CORS headers and the
    # page can read the error.
    add_csrf_protection(app, secret=settings.session_secret.get_secret_value())
    add_body_limit(app)
    # Outside the CSRF check and the size limit, so their refusals get the headers too.
    add_security_headers(app, https_only=is_prod)
    hide_queries()

    # CORS: only the frontend origin, never "*" (SECURITY.md section 7).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    app.add_exception_handler(RateLimitedError, _rate_limited)
    app.add_exception_handler(RedisUnavailableError, _redis_unavailable)
    app.add_exception_handler(PermissionDeniedError, _permission_denied)
    app.add_exception_handler(OwnerNotConfirmedError, owner_not_confirmed)
    app.include_router(auth_router)
    app.include_router(two_factor_router)
    app.include_router(google_router)
    app.include_router(account_router)
    app.include_router(name_router)
    app.include_router(admin_router)
    app.include_router(report_review_router)  # /scans/atlas-regions before /scans/{scan_id}
    app.include_router(scans_router)
    app.include_router(reports_router)
    app.include_router(patient_details_router)
    app.include_router(benchmarks_router)

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    passwords.warm_up()
    return app

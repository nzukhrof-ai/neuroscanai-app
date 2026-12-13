"""NeuroScanAI API entry point.

Run locally:  uv run uvicorn app.main:create_app --factory --reload
(The app is built on start-up, not on import, so importing this module never needs a .env.)
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, get_settings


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

    # CORS: only the frontend origin, never "*" (SECURITY.md section 7).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    @app.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app

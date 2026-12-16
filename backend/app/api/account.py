"""/auth/me/...: the user's own account as a whole. Under /auth, which Caddy already sends to the
API (D75)."""

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentSessionDep, DbDep, FileStoreDep, LimiterDep
from app.core.time import utcnow
from app.services import data_export

router = APIRouter(prefix="/auth/me", tags=["account"])


class ZipResponse(StreamingResponse):
    media_type = "application/zip"


@router.get("/export", response_class=ZipResponse, responses={403: {}, 429: {}})
def export_my_data(
    current: CurrentSessionDep, db: DbDep, limiter: LimiterDep, store: FileStoreDep
) -> ZipResponse:
    """Your account, scans, results and reports as one zip, made while it is sent.
    There is no Content-Length, because the size is not known at the start."""
    content = data_export.export_own_data(db, store, limiter, user=current.user)
    name = f"neuroscanai-data-{utcnow():%Y-%m-%d}.zip"
    return ZipResponse(content, headers={"Content-Disposition": f'attachment; filename="{name}"'})

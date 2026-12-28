"""The stored tumor outline of a result, ready for the checker. Used by the worker when a report is
written and by the web process when a clinician edits a sentence, so both compare with the same
outline in the same way."""

from sqlalchemy.orm import Session

from app.cgvm.placement import Placement
from app.inference.registry import REAL_3D_ANALYZER
from app.models import Analysis, Scan
from app.reports.build import InvalidReportError
from app.reports.interfaces import MaskFile
from app.schemas.scans import t2_warning
from app.services.scans import mask_of
from app.services.storage import FileStore
from app.services.uploads import MAX_3D_BYTES


def mask_file(db: Session, store: FileStore, scan: Scan, analysis: Analysis) -> MaskFile | None:
    stored = mask_of(db, scan, analysis)
    if stored is None:
        if analysis.facts.get("mask_file") is not None:
            raise InvalidReportError("the result names a mask that is not stored")
        return None
    placement, misplaced = _position(analysis)
    db.expunge(stored)  # read() is called after the transaction has ended
    return MaskFile(
        path=store.path_for(stored.id),
        read=lambda: store.read_all(stored, max_bytes=MAX_3D_BYTES),
        # The real 3D models store tumor core (1) and edema (2); older masks are 0 and 1 (D178).
        labels="dataset501" if analysis.model_name == REAL_3D_ANALYZER else "binary",
        t2_unusable=t2_warning(scan) is not None,
        placement=placement,
        misplaced=misplaced,
    )


def _position(analysis: Analysis) -> tuple[Placement | None, bool]:
    """Where the 3D process found the scan on the atlas (D240). A stored placement that cannot be
    read counts as none: the scan is then misplaced, and no location is checked."""
    location = (analysis.model_details or {}).get("location")
    if not isinstance(location, dict):
        return None, False
    misplaced = location.get("misplaced") is True
    if location.get("placement") is None:
        return None, misplaced
    try:
        return Placement.from_json(location["placement"]), misplaced
    except ValueError:
        return None, True

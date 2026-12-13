"""Reading a user's own scans. Every query filters by owner (SECURITY.md section 5, D49)."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.permissions import Action
from app.models import Analysis, Scan, User


class ScanNotFoundError(Exception):
    """No such scan for this user. Another user's scan is reported exactly like a missing one."""


def get_own_scan(db: Session, user: User, scan_id: uuid.UUID, action: Action) -> Scan:
    permissions.require(user, action)
    scan = db.scalar(select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id))
    if scan is None:
        raise ScanNotFoundError
    return scan


def latest_facts(db: Session, scan: Scan) -> dict[str, Any] | None:
    return db.scalar(
        select(Analysis.facts)
        .where(Analysis.scan_id == scan.id)
        .order_by(Analysis.created_at.desc())
        .limit(1)
    )

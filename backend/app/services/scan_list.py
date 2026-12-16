"""A user's own scans as a list (history page) and as counts (dashboard). Only their own: every
query filters by owner (D49). Nothing here opens a file, so nothing is audited."""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TypeVarTuple

from sqlalchemy import ColumnElement, ScalarSelect, Select, func, select, tuple_
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.permissions import Action
from app.inference.contract import TumorLabel
from app.models import Analysis, ReportRecord, ReportStatus, Scan, ScanStatus, User

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
Columns = TypeVarTuple("Columns")
_CURSOR = re.compile(r"([0-9]{1,17})_([0-9a-f]{32})")


class StatusFilter(StrEnum):
    ACTIVE = "active"  # waiting or being analysed
    DONE = "done"
    FAILED = "failed"
    REJECTED = "rejected"


_STATUSES = {
    StatusFilter.ACTIVE: (ScanStatus.QUEUED, ScanStatus.PROCESSING),
    StatusFilter.DONE: (ScanStatus.DONE,),
    StatusFilter.FAILED: (ScanStatus.FAILED,),
    StatusFilter.REJECTED: (ScanStatus.REJECTED,),
}


class BadCursorError(ValueError):
    """`after` is not a value this API handed out."""


@dataclass(frozen=True)
class ScanRow:
    scan: Scan
    analysis: Analysis | None
    report: ReportStatus | None


@dataclass(frozen=True)
class ScanPage:
    rows: list[ScanRow]
    total: int  # all scans that match the filters, not only this page
    next_cursor: str | None


@dataclass(frozen=True)
class ScanCounts:
    analysed_since: int
    active: int
    uncertain: int


def _encode_cursor(scan: Scan) -> str:
    """The place of a scan in the list. Not its id alone: the scan may be deleted before the next
    page is asked for."""
    return f"{(scan.created_at - _EPOCH) // timedelta(microseconds=1)}_{scan.id.hex}"


def _decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    match = _CURSOR.fullmatch(value)
    if match is None:
        raise BadCursorError
    try:
        return _EPOCH + timedelta(microseconds=int(match[1])), uuid.UUID(match[2])
    except OverflowError as exc:
        raise BadCursorError from exc


def _newest_analysis_id() -> ScalarSelect[uuid.UUID]:
    return (
        select(Analysis.id)
        .where(Analysis.scan_id == Scan.id)
        .order_by(Analysis.created_at.desc())
        .limit(1)
        .correlate(Scan)
        .scalar_subquery()
    )


def _with_result(query: Select[*Columns]) -> Select[*Columns]:
    return query.select_from(Scan).outerjoin(Analysis, Analysis.id == _newest_analysis_id())


def _is_uncertain() -> ColumnElement[bool]:
    uncertain: ColumnElement[bool] = Analysis.facts["tumor_type"]["uncertain"].as_boolean()
    return uncertain.is_(True)


def list_own_scans(
    db: Session,
    user: User,
    *,
    limit: int,
    after: str | None = None,
    status: StatusFilter | None = None,
    result: TumorLabel | None = None,
    uncertain: bool = False,
) -> ScanPage:
    """Newest first. Raises BadCursorError."""
    permissions.require(user, Action.VIEW_SCAN)
    conditions: list[ColumnElement[bool]] = [Scan.owner_id == user.id]
    if status is not None:
        conditions.append(Scan.status.in_(_STATUSES[status]))
    if result is not None:
        conditions.append(Analysis.facts["tumor_type"]["label"].as_string() == result.value)
    if uncertain:
        conditions.append(_is_uncertain())

    total = db.scalar(_with_result(select(func.count(Scan.id))).where(*conditions)) or 0
    query = (
        _with_result(select(Scan, Analysis, ReportRecord.status))
        .outerjoin(ReportRecord, ReportRecord.analysis_id == Analysis.id)
        .where(*conditions)
        .order_by(Scan.created_at.desc(), Scan.id.desc())
        .limit(limit + 1)  # one more, to know whether there is a next page
    )
    if after is not None:
        query = query.where(tuple_(Scan.created_at, Scan.id) < tuple_(*_decode_cursor(after)))
    rows = [ScanRow(scan, analysis, report) for scan, analysis, report in db.execute(query)]
    more = len(rows) > limit
    rows = rows[:limit]
    return ScanPage(rows, total, _encode_cursor(rows[-1].scan) if more else None)


def count_own_scans(db: Session, user: User, *, since: datetime) -> ScanCounts:
    permissions.require(user, Action.VIEW_SCAN)
    done = Scan.status == ScanStatus.DONE
    row = db.execute(
        _with_result(
            select(
                func.count().filter(done, Scan.created_at >= since),
                func.count().filter(Scan.status.in_(_STATUSES[StatusFilter.ACTIVE])),
                func.count().filter(done, _is_uncertain()),
            )
        ).where(Scan.owner_id == user.id)
    ).one()
    return ScanCounts(analysed_since=row[0], active=row[1], uncertain=row[2])

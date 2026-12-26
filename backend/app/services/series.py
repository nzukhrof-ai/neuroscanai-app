"""Choosing the T1C and the T2 when an upload holds several series (D227).

The worker (app/worker/process.py) leaves one encrypted raw file per usable series, and this list,
encrypted like every file and deleted with the choice. The choice keeps one file per role and
deletes all others with their keys, in one transaction, and queues the study.

Two series that cannot be analysed together are refused here, before anything is deleted, so that
the user can choose again. The worker checks the chosen files once more, from the files themselves.
"""

import base64
import json
import uuid
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.permissions import Action
from app.core.rate_limit import RedisContext
from app.models import FileKind, MriSequence, Scan, ScanStatus, StoredFile, User
from app.services.audit import AuditEvent, record_event
from app.services.scans import ScanNotFoundError, get_own_scan
from app.services.storage import FileStore
from app.services.uploads import enqueue
from app.worker.limits import MAX_PREVIEW_BYTES, MAX_SERIES
from app.worker.parsing.clean import same_grid
from app.worker.protocol import SeriesInfo

_PNG = b"\x89PNG\r\n\x1a\n"
# Two uploads can each hold MAX_SERIES series; pictures are written as base64.
MAX_LIST_BYTES = 2 * MAX_SERIES * (2 * MAX_PREVIEW_BYTES + 4096)


class ChoiceRefusal(StrEnum):
    NOT_CHOOSING = "not_choosing"  # chosen already, given up, or never needed
    NOT_ON_THE_LIST = "not_on_the_list"  # a missing or extra role, or a series not offered for it
    SAME_SERIES = "same_series"
    DIFFERENT_EXAMINATION = "different_examination"
    DIFFERENT_GRID = "different_grid"


class ChoiceRefusedError(Exception):
    def __init__(self, reason: ChoiceRefusal) -> None:
        super().__init__(reason.value)
        self.reason = reason


class PreviewNotFoundError(Exception):
    """This series has no picture, or there is no such series."""


def is_preview(content: bytes) -> bool:
    return content.startswith(_PNG) and len(content) <= MAX_PREVIEW_BYTES


@dataclass(frozen=True)
class OfferedSeries:
    info: SeriesInfo
    roles: tuple[MriSequence, ...]  # what it can be chosen as
    preview: bytes | None


@dataclass(frozen=True)
class SettledFile:
    """The other file of the study, which holds one series: there is nothing to choose for it."""

    series: SeriesInfo


@dataclass(frozen=True)
class SeriesList:
    series: list[OfferedSeries]
    settled: SettledFile | None

    @property
    def roles(self) -> list[MriSequence]:
        """What must be chosen."""
        offered = {role for one in self.series for role in one.roles}
        return [role for role in (MriSequence.T1C, MriSequence.T2) if role in offered]

    def to_json(self) -> bytes:
        return json.dumps(
            {
                "series": [
                    {
                        "info": one.info.model_dump(mode="json"),
                        "roles": [role.value for role in one.roles],
                        "preview": base64.b64encode(one.preview).decode() if one.preview else None,
                    }
                    for one in self.series
                ],
                "settled": self.settled.series.model_dump(mode="json") if self.settled else None,
            }
        ).encode()

    @staticmethod
    def from_json(content: bytes) -> "SeriesList":
        data = json.loads(content)
        return SeriesList(
            series=[
                OfferedSeries(
                    info=SeriesInfo.model_validate(one["info"]),
                    roles=tuple(MriSequence(role) for role in one["roles"]),
                    preview=base64.b64decode(one["preview"]) if one["preview"] else None,
                )
                for one in data["series"]
            ],
            settled=SettledFile(SeriesInfo.model_validate(data["settled"]))
            if data["settled"]
            else None,
        )


def _load(db: Session, store: FileStore, scan: Scan) -> SeriesList:
    stored = db.scalar(
        select(StoredFile).where(
            StoredFile.scan_id == scan.id,
            StoredFile.owner_id == scan.owner_id,
            StoredFile.kind == FileKind.SERIES_LIST,
        )
    )
    if scan.status is not ScanStatus.CHOOSING_SERIES or stored is None:
        raise ChoiceRefusedError(ChoiceRefusal.NOT_CHOOSING)
    return SeriesList.from_json(store.read_all(stored, max_bytes=MAX_LIST_BYTES))


def list_own_series(
    db: Session, store: FileStore, *, user: User, scan_id: uuid.UUID
) -> tuple[Scan, SeriesList]:
    scan = get_own_scan(db, user, scan_id, Action.VIEW_SCAN)
    return scan, _load(db, store, scan)


def own_preview(
    db: Session, store: FileStore, *, user: User, scan_id: uuid.UUID, number: int
) -> bytes:
    _, listed = list_own_series(db, store, user=user, scan_id=scan_id)
    for one in listed.series:
        if one.info.number == number and one.preview is not None:
            return one.preview
    raise PreviewNotFoundError


def _check_pair(t1c: SeriesInfo, t2: SeriesInfo) -> None:
    """The rules of app.worker.parsing.clean.clean_study, on what the list knows."""

    def both(a: str | None, b: str | None) -> bool:
        return a is not None and b is not None

    if both(t1c.series_key, t2.series_key) and t1c.series_key == t2.series_key:
        raise ChoiceRefusedError(ChoiceRefusal.SAME_SERIES)
    for a, b in ((t1c.patient_key, t2.patient_key), (t1c.study_key, t2.study_key)):
        if both(a, b) and a != b:
            raise ChoiceRefusedError(ChoiceRefusal.DIFFERENT_EXAMINATION)
    if t1c.shape is None or t2.shape is None or t1c.affine is None or t2.affine is None:
        raise ChoiceRefusedError(ChoiceRefusal.DIFFERENT_GRID)
    grids = [np.array(one, dtype=np.float64).reshape(4, 4) for one in (t1c.affine, t2.affine)]
    if not same_grid(t1c.shape, grids[0], t2.shape, grids[1]):
        raise ChoiceRefusedError(ChoiceRefusal.DIFFERENT_GRID)


def _check(listed: SeriesList, chosen: dict[MriSequence, int]) -> None:
    if set(chosen) != set(listed.roles):
        raise ChoiceRefusedError(ChoiceRefusal.NOT_ON_THE_LIST)
    by_number = {one.info.number: one for one in listed.series}
    picked: dict[MriSequence, SeriesInfo] = {}
    for role, number in chosen.items():
        one = by_number.get(number)
        if one is None or role not in one.roles or one.info.problem is not None:
            raise ChoiceRefusedError(ChoiceRefusal.NOT_ON_THE_LIST)
        picked[role] = one.info
    if len(set(chosen.values())) < len(chosen):
        raise ChoiceRefusedError(ChoiceRefusal.SAME_SERIES)
    infos = list(picked.values())
    if listed.settled is not None:
        infos.append(listed.settled.series)
    if len(infos) == 2:  # one, for a study started without a T2 (D181)
        _check_pair(infos[0], infos[1])


def choose(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    *,
    user: User,
    scan_id: uuid.UUID,
    chosen: dict[MriSequence, int],
) -> None:
    """Keeps the chosen series, deletes the others and the list, and queues the study."""
    permissions.require(user, Action.UPLOAD_SCAN)
    try:
        # Locked: of two choices, or a choice and the sweep, the second finds the scan not waiting.
        scan = db.scalar(
            select(Scan).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
        )
        if scan is None:
            raise ScanNotFoundError
        listed = _load(db, store, scan)
        _check(listed, chosen)
        role_of = {number: role for role, number in chosen.items()}
        deleted: list[uuid.UUID] = []
        kept = 0
        for stored in db.scalars(select(StoredFile).where(StoredFile.scan_id == scan_id)).all():
            if stored.kind is FileKind.QUARANTINE and stored.series_number is None:
                continue  # the other file of the study
            role = role_of.get(stored.series_number) if stored.series_number is not None else None
            if role is None:
                deleted.append(stored.id)
                db.delete(stored)  # with its key: unreadable from here on
            else:
                stored.sequence, stored.series_number = role, None
                kept += 1
        if kept != len(chosen):
            raise ChoiceRefusedError(ChoiceRefusal.NOT_ON_THE_LIST)
        scan.status = ScanStatus.QUEUED
        record_event(
            db,
            AuditEvent.SERIES_CHOSEN,
            actor_user_id=user.id,
            details={
                "scan_id": str(scan_id),
                "found": len(listed.series),
                "kept": kept,
                "deleted": len(listed.series) - kept,
            },
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise
    store.remove_from_disk(deleted)
    enqueue(redis, scan_id)

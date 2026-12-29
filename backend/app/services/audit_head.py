"""The newest audit entry, signed and kept outside the database (D253).

The hash chain alone cannot show that the newest entries were deleted, or that somebody with full
rights on the database changed an entry and wrote every later one anew. So the worker writes the id
and hash of the newest entry to a small file in the storage folder every minute, signed with
AUDIT_HEAD_KEY (HMAC-SHA256). The key is only in .env, never in the database.

A new head is signed only if the old one still fits: its signature is ours, its entry is still there
with the same hash, and the chain from it to the newest entry is whole. Otherwise the old head stays
as evidence and the worker logs an error.

What it cannot show: a change to entries of the last minute; a change by somebody who has the key
and the file; the file put back to an older, valid one. If the file is deleted the worker starts a
new one, and `since` in it (also signed) shows that it did.
"""

import hashlib
import hmac
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.models.audit import AuditLog
from app.services.audit import verify_chain

logger = logging.getLogger(__name__)

FILE_NAME = "audit_head.json"
_VERSION = 1
# Only one worker at a time reads and replaces the file.
_HEAD_LOCK_KEY = 7_315_002_253


class HeadState(StrEnum):
    OK = "ok"
    NOT_SIGNED = "there is no signed head yet; the worker makes one within a minute"
    NOT_OURS = "the signed head was changed, or signed with another AUDIT_HEAD_KEY"
    ENTRY_GONE = "the signed entry is no longer in the log: the newest entries were deleted"
    ENTRY_CHANGED = "the signed entry has another hash now: the log was written anew"
    CHAIN_BROKEN = "the entries after the signed one do not fit together"


@dataclass(frozen=True)
class Head:
    entry_id: int
    entry_hash: bytes
    signed_at: datetime
    since: datetime  # when signing started; carried from head to head

    def _message(self) -> dict[str, str | int]:
        return {
            "version": _VERSION,
            "entry_id": self.entry_id,
            "entry_hash": self.entry_hash.hex(),
            "signed_at": self.signed_at.isoformat(),
            "since": self.since.isoformat(),
        }

    def signature(self, key: str) -> str:
        message = json.dumps(self._message(), sort_keys=True, separators=(",", ":"))
        return hmac.new(key.encode(), message.encode("ascii"), hashlib.sha256).hexdigest()

    def to_json(self, key: str) -> str:
        return json.dumps({**self._message(), "signature": self.signature(key)}, indent=2) + "\n"


@dataclass(frozen=True)
class HeadCheck:
    state: HeadState
    head: Head | None = None


class AuditHead:
    def __init__(self, folder: Path, key: str) -> None:
        self.path = folder / FILE_NAME
        self._key = key
        self._last_problem: HeadState | None = None

    @property
    def enabled(self) -> bool:
        return bool(self._key)

    def _read(self) -> HeadCheck:
        try:
            text = self.path.read_text("utf-8")
        except FileNotFoundError:
            return HeadCheck(HeadState.NOT_SIGNED)
        try:
            data = json.loads(text)
            head = Head(
                entry_id=int(data["entry_id"]),
                entry_hash=bytes.fromhex(data["entry_hash"]),
                signed_at=datetime.fromisoformat(data["signed_at"]),
                since=datetime.fromisoformat(data["since"]),
            )
            signature = str(data["signature"]).encode()
        except (ValueError, TypeError, KeyError):
            return HeadCheck(HeadState.NOT_OURS)
        if not hmac.compare_digest(signature, head.signature(self._key).encode()):
            return HeadCheck(HeadState.NOT_OURS)
        return HeadCheck(HeadState.OK, head)

    def check(self, db: Session) -> HeadCheck:
        """Does the signed head still fit the log? Entries before it: `verify_chain`."""
        found = self._read()
        if found.head is None:
            return found
        stored = db.scalar(select(AuditLog.entry_hash).where(AuditLog.id == found.head.entry_id))
        if stored is None:
            return HeadCheck(HeadState.ENTRY_GONE, found.head)
        if stored != found.head.entry_hash:
            return HeadCheck(HeadState.ENTRY_CHANGED, found.head)
        if not verify_chain(db, after=(found.head.entry_id, stored)).ok:
            return HeadCheck(HeadState.CHAIN_BROKEN, found.head)
        return found

    def sign_newest(self, db: Session, *, start_over: bool = False) -> HeadCheck:
        """Sign the newest entry, if the head signed before still fits. `start_over` skips that
        check, for a new database: only a person decides that (`app.cli audit-sign`)."""
        db.execute(select(func.pg_advisory_xact_lock(_HEAD_LOCK_KEY)))
        before = HeadCheck(HeadState.NOT_SIGNED) if start_over else self.check(db)
        if before.state not in (HeadState.OK, HeadState.NOT_SIGNED):
            return before
        newest = db.execute(
            select(AuditLog.id, AuditLog.entry_hash).order_by(AuditLog.id.desc()).limit(1)
        ).one_or_none()
        if newest is None or (before.head and before.head.entry_id == newest.id):
            return before
        now = utcnow()
        head = Head(newest.id, newest.entry_hash, now, before.head.since if before.head else now)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".tmp")
        partial.write_text(head.to_json(self._key), "utf-8")
        os.replace(partial, self.path)  # never half a file
        return HeadCheck(HeadState.OK, head)

    def keep_signed(self, sessions: Callable[[], Session]) -> None:
        """The worker's step, every minute. Never raises; a problem is logged once, not every
        minute."""
        if not self.enabled:
            return
        try:
            with sessions() as db:
                result = self.sign_newest(db)
                db.rollback()  # nothing was written; ends the lock
        except Exception:
            logger.exception("the newest audit entry could not be signed")
            return
        problem = None if result.state in (HeadState.OK, HeadState.NOT_SIGNED) else result.state
        if problem and problem is not self._last_problem:
            logger.error(
                "AUDIT LOG: %s. Nothing new is signed. Run: python -m app.cli audit-verify", problem
            )
        self._last_problem = problem

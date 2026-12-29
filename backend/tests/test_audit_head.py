"""The signed copy of the newest audit entry (D253): what the hash chain alone cannot show."""

import json
import logging
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import cli
from app.core.config import Settings
from app.models import AuditLog
from app.services.audit import AuditEvent, compute_entry_hash, record_event, verify_chain
from app.services.audit_head import AuditHead, HeadState
from app.services.storage import FileStore
from tests.conftest import Outbox

KEY = "test-only-audit-head-key-0123456789-abcdef"


def add(db: Session, count: int = 1) -> None:
    for number in range(count):
        record_event(db, AuditEvent.LOGGED_OUT, details={"number": number})
    db.commit()


def without_trigger(db: Session, statement: str, **values: object) -> None:
    """What somebody with full rights on the database could do."""
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
    db.execute(text(statement), values)
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))
    db.commit()
    db.expire_all()


@pytest.fixture
def head(tmp_path: Path) -> AuditHead:
    return AuditHead(tmp_path / "storage", KEY)


def newest_id(db: Session) -> int:
    return db.scalars(select(AuditLog.id).order_by(AuditLog.id.desc()).limit(1)).one()


def test_signs_the_newest_entry_and_follows_the_log(db: Session, head: AuditHead) -> None:
    assert head.sign_newest(db).state is HeadState.NOT_SIGNED  # an empty log
    add(db, 3)
    first = head.sign_newest(db)
    assert first.state is HeadState.OK and first.head is not None
    assert first.head.entry_id == newest_id(db)
    add(db, 2)
    assert head.check(db).state is HeadState.OK  # entries added after signing are normal
    second = head.sign_newest(db)
    assert second.head is not None and second.head.entry_id == newest_id(db)
    assert second.head.since == first.head.since
    assert KEY not in head.path.read_text("utf-8")
    assert [path.name for path in head.path.parent.iterdir()] == ["audit_head.json"]


def test_deleting_the_newest_entries_shows(db: Session, head: AuditHead) -> None:
    add(db, 5)
    head.sign_newest(db)
    before = head.path.read_bytes()
    without_trigger(db, "DELETE FROM audit_log WHERE id > :id", id=newest_id(db) - 2)
    assert verify_chain(db).ok  # the chain alone does not notice
    assert head.check(db).state is HeadState.ENTRY_GONE
    add(db)
    assert head.sign_newest(db).state is HeadState.ENTRY_GONE  # and it is not signed over
    assert head.path.read_bytes() == before


def test_writing_the_log_anew_shows(db: Session, head: AuditHead) -> None:
    add(db, 3)
    head.sign_newest(db)
    previous = bytes(32)
    for row in list(db.scalars(select(AuditLog).order_by(AuditLog.id))):
        details = {"number": 99}
        entry_hash = compute_entry_hash(
            occurred_at=row.occurred_at,
            event_type=row.event_type,
            actor_user_id=row.actor_user_id,
            details=dict(details),
            prev_hash=previous,
        )
        without_trigger(
            db,
            "UPDATE audit_log SET details = CAST(:d AS jsonb), prev_hash = :p, entry_hash = :h "
            "WHERE id = :id",
            d=json.dumps(details),
            p=previous,
            h=entry_hash,
            id=row.id,
        )
        previous = entry_hash
    assert verify_chain(db).ok
    assert head.check(db).state is HeadState.ENTRY_CHANGED


def test_a_change_after_the_signed_entry_is_not_signed(db: Session, head: AuditHead) -> None:
    add(db, 2)
    head.sign_newest(db)
    add(db, 3)
    without_trigger(
        db, "UPDATE audit_log SET event_type = 'auth.registered' WHERE id = :id", id=newest_id(db)
    )
    assert head.sign_newest(db).state is HeadState.CHAIN_BROKEN


@pytest.mark.parametrize("change", ["entry_id", "signed_at", "since", "signature", "not json"])
def test_a_changed_file_is_not_trusted(db: Session, head: AuditHead, change: str) -> None:
    add(db, 2)
    head.sign_newest(db)
    if change == "not json":
        head.path.write_text("{", "utf-8")
    else:
        data = json.loads(head.path.read_text("utf-8"))
        data[change] = {"entry_id": 1, "signature": "0" * 64}.get(change, "2026-01-01T00:00:00")
        head.path.write_text(json.dumps(data), "utf-8")
    assert head.check(db).state is HeadState.NOT_OURS
    assert head.sign_newest(db).state is HeadState.NOT_OURS


def test_another_key_does_not_fit(db: Session, head: AuditHead) -> None:
    add(db)
    head.sign_newest(db)
    assert AuditHead(head.path.parent, KEY[::-1]).check(db).state is HeadState.NOT_OURS


def test_the_worker_logs_a_problem_once_and_never_stops(
    db: Session, head: AuditHead, caplog: pytest.LogCaptureFixture
) -> None:
    sessions = cast(Callable[[], Session], lambda: nullcontext(db))
    AuditHead(head.path.parent, "").keep_signed(sessions)
    assert not head.path.exists()  # off without a key
    add(db, 2)
    head.keep_signed(sessions)
    assert head.path.exists()
    without_trigger(db, "DELETE FROM audit_log WHERE id = :id", id=newest_id(db))
    with caplog.at_level(logging.ERROR):
        head.keep_signed(sessions)
        head.keep_signed(sessions)
    assert len([r for r in caplog.records if "AUDIT LOG" in r.getMessage()]) == 1

    def down() -> Session:
        raise RuntimeError("database is gone")

    head.keep_signed(down)


class Cli:
    def __init__(self, db: Session, root: Path) -> None:
        self.db, self.root = db, root

    def __call__(self, *argv: str, key: str = KEY) -> tuple[int, str]:
        lines: list[str] = []
        code = cli.run(
            argv,
            session_factory=lambda: nullcontext(self.db),
            mailer=Outbox(),
            origin="http://localhost:3000",
            store=FileStore(self.root, bytes(range(32))),
            audit_head_key=key,
            out=lines.append,
        )
        return code, "\n".join(lines)


def test_the_verify_command(db: Session, head: AuditHead) -> None:
    run = Cli(db, head.path.parent)
    add(db, 4)
    code, said = run("audit-verify")
    assert code == 1 and "no signed head yet" in said
    head.sign_newest(db)
    code, said = run("audit-verify")
    assert (
        code == 0 and "4 entries, all fit together" in said and "Signed newest entry: fits" in said
    )
    code, said = run("audit-verify", key="")
    assert code == 1 and "NOT CHECKED" in said

    without_trigger(db, "DELETE FROM audit_log WHERE id = :id", id=newest_id(db))
    code, said = run("audit-verify")
    assert code == 1 and "newest entries were deleted" in said


def test_starting_over_is_a_persons_decision(db: Session, head: AuditHead) -> None:
    run = Cli(db, head.path.parent)
    add(db, 3)
    head.sign_newest(db)
    without_trigger(db, "DELETE FROM audit_log WHERE id = :id", id=newest_id(db))
    with pytest.raises(SystemExit):
        run("audit-sign")  # --start-over must be said
    assert run("audit-sign", "--start-over")[0] == 0
    assert run("audit-verify")[0] == 0
    assert run("audit-sign", "--start-over", key="")[0] == 1
    without_trigger(db, "UPDATE audit_log SET event_type = 'x' WHERE id = :id", id=newest_id(db))
    code, said = run("audit-sign", "--start-over")
    assert code == 1 and "does not fit together" in said


@pytest.mark.parametrize("value", ["change-me-audit-head-key-at-least-32-characters", "too short"])
def test_example_and_short_keys_are_refused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    assert settings.audit_head_key.get_secret_value() == ""  # empty is allowed: off
    monkeypatch.setenv("AUDIT_HEAD_KEY", value)
    with pytest.raises(ValidationError, match="AUDIT_HEAD_KEY"):
        Settings(_env_file=None)

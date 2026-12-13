"""The worker: claiming, the sandboxed child, storing the clean image, deleting the quarantine,
and the sweep. Real database, Redis and child processes; synthetic data only."""

import gzip
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path

import nibabel as nib
import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.rate_limit import RedisContext
from app.core.time import utcnow
from app.models import (
    FileKind,
    InputType,
    Scan,
    ScanStatus,
    StoredFile,
    UploadFormat,
    User,
)
from app.schemas.scans import ERROR_MESSAGES
from app.services import job_queue, uploads
from app.services.storage import FileStore
from app.worker import process, sweep
from app.worker.errors import ErrorCode
from app.worker.protocol import ChildReport, encode
from app.worker.sandbox import Outcome, SandboxResult
from tests import synthetic
from tests.helpers import add_user, audit_events
from tests.synthetic import IDENTIFYING

MASTER = bytes(range(32))


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def user(db: Session) -> User:
    return add_user(db)


def _upload(db: Session, store: FileStore, redis: RedisContext, user: User, data: bytes) -> Scan:
    accepted = uploads.receive(
        db, store, redis, user=user, chunks=iter([data]), declared_bytes=len(data)
    )
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    return scan


def _files(db: Session, scan: Scan, kind: FileKind) -> list[StoredFile]:
    return list(
        db.scalars(select(StoredFile).where(StoredFile.scan_id == scan.id, StoredFile.kind == kind))
    )


def _on_disk(store: FileStore) -> list[Path]:
    return [p for p in store.root.rglob("*") if p.is_file()] if store.root.exists() else []


def _fake(outcome: Outcome, stdout: bytes = b"") -> process.Sandbox:
    def sandbox(*_: object, **__: object) -> SandboxResult:
        return SandboxResult(outcome, stdout)

    return sandbox


# ---------------------------------------------------------------- end to end (real child)


def test_png_is_cleaned_stored_and_its_quarantine_deleted(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    quarantine = _files(db, scan, FileKind.QUARANTINE)[0]
    quarantine_path = store.path_for(quarantine.id)

    process.process_scan(db, store, scan.id)

    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.error_code is None
    assert scan.finished_at is not None
    assert scan.input_type is InputType.IMAGE_2D
    assert scan.burned_in_text_warning is True
    assert _files(db, scan, FileKind.QUARANTINE) == []
    assert not quarantine_path.exists()
    [image] = _files(db, scan, FileKind.IMAGE)
    clean = store.read_all(image, max_bytes=10**6)
    assert clean.startswith(b"\x89PNG")
    assert b"SYNTHETIC" not in clean
    assert [p.name for p in _on_disk(store)] == [f"{image.id.hex}.enc"]
    event = audit_events(db)[-1]
    assert event.event_type == "scan.finished"
    assert event.details == {"scan_id": str(scan.id), "status": "done", "error_code": None}


def test_dicom_series_is_stored_as_a_clean_volume(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    archive = synthetic.zip_of([(f"{i}.dcm", f) for i, f in enumerate(synthetic.dicom_series(5))])
    scan = _upload(db, store, redis, user, archive)
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.input_type is InputType.VOLUME_3D
    assert scan.burned_in_text_warning is False
    [image] = _files(db, scan, FileKind.IMAGE)
    raw = gzip.decompress(store.read_all(image, max_bytes=10**7))
    assert [v for v in IDENTIFYING if v in raw] == []
    assert nib.Nifti1Image.from_bytes(raw).shape == (5, 6, 5)


def test_a_ct_scan_is_rejected_and_nothing_is_kept(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.dicom_slice(modality="CT"))
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert scan.status is ScanStatus.REJECTED
    assert scan.error_code == ErrorCode.NOT_MRI
    assert db.scalars(select(StoredFile)).all() == []
    assert _on_disk(store) == []


# ---------------------------------------------------------------- outcomes (fake child)


@pytest.mark.parametrize(
    ("sandbox", "status", "code"),
    [
        (_fake(Outcome.TIMEOUT), ScanStatus.FAILED, ErrorCode.TIMEOUT),
        (_fake(Outcome.CRASHED), ScanStatus.FAILED, ErrorCode.WORKER_FAILED),
        (_fake(Outcome.FINISHED, b"garbage"), ScanStatus.FAILED, ErrorCode.WORKER_FAILED),
        (
            _fake(Outcome.FINISHED, encode(ChildReport(ok=True), {})),  # ok but no image
            ScanStatus.FAILED,
            ErrorCode.WORKER_FAILED,
        ),
        (
            _fake(
                Outcome.FINISHED,
                encode(ChildReport(ok=False, error_code=ErrorCode.ARCHIVE_UNSAFE), {}),
            ),
            ScanStatus.REJECTED,
            ErrorCode.ARCHIVE_UNSAFE,
        ),
    ],
)
def test_every_outcome_ends_in_a_final_state_without_the_quarantine(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    sandbox: process.Sandbox,
    status: ScanStatus,
    code: ErrorCode,
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, sandbox=sandbox)
    db.refresh(scan)
    assert scan.status is status
    assert scan.error_code == code
    assert db.scalars(select(StoredFile)).all() == []
    assert _on_disk(store) == []


def test_the_child_gets_the_plaintext_and_the_agreed_limits(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    seen: dict[str, object] = {}

    def sandbox(module: str, args: list[str], stdin: bytes, **limits: object) -> SandboxResult:
        seen.update(module=module, args=args, stdin=stdin, **limits)
        return SandboxResult(Outcome.TIMEOUT)

    data = synthetic.png()
    scan = _upload(db, store, redis, user, data)
    process.process_scan(db, store, scan.id, sandbox=sandbox)
    assert seen == {
        "module": "app.worker.child",
        "args": ["png"],
        "stdin": data,
        "timeout_seconds": 30,
        "memory_bytes": 3 * 1024**3,
    }

    scan3d = _upload(db, store, redis, user, synthetic.gz(synthetic.nifti()))
    process.process_scan(db, store, scan3d.id, sandbox=sandbox)
    assert seen["timeout_seconds"] == 180


def test_a_tampered_quarantine_file_fails_safely(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    path = store.path_for(_files(db, scan, FileKind.QUARANTINE)[0].id)
    damaged = bytearray(path.read_bytes())
    damaged[-1] ^= 1
    path.write_bytes(bytes(damaged))
    process.process_scan(db, store, scan.id, sandbox=_fake(Outcome.CRASHED))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)


def test_a_scan_is_processed_only_once(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    calls: list[int] = []

    def counting(*_: object, **__: object) -> SandboxResult:
        calls.append(1)
        return SandboxResult(Outcome.TIMEOUT)

    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, sandbox=counting)
    process.process_scan(db, store, scan.id, sandbox=counting)  # a duplicate job
    process.process_scan(db, store, uuid.uuid4(), sandbox=counting)  # an unknown scan
    assert calls == [1]


def test_result_is_dropped_if_the_scan_stopped_processing_meanwhile(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())

    def slow_child(*_: object, **__: object) -> SandboxResult:
        # Meanwhile the sweep gave up on this scan.
        db.execute(
            update(Scan)
            .where(Scan.id == scan.id)
            .values(status="failed", error_code="interrupted", finished_at=utcnow())
        )
        db.commit()
        return SandboxResult(Outcome.TIMEOUT)

    process.process_scan(db, store, scan.id, sandbox=slow_child)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, "interrupted")


# ---------------------------------------------------------------- sweep


def _age(db: Session, scan: Scan, *, minutes: float) -> None:
    then = utcnow() - timedelta(minutes=minutes)
    scan.created_at = then
    scan.updated_at = then
    db.commit()


def test_sweep_requeues_lost_jobs_once(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    redis.client.delete(job_queue.queue_key(redis))  # the job was lost
    assert sweep.sweep(db, store, redis).requeued == 0  # too recent to count as lost
    _age(db, scan, minutes=3)
    assert sweep.sweep(db, store, redis).requeued == 1
    assert sweep.sweep(db, store, redis).requeued == 0  # already in the queue
    assert redis.client.lrange(job_queue.queue_key(redis), 0, -1) == [job_queue.encode_job(scan.id)]


def test_sweep_gives_up_on_stale_and_expired_scans(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    stale = _upload(db, store, redis, user, synthetic.png())
    assert process.claim(db, stale.id)
    expired = _upload(db, store, redis, user, synthetic.png())
    _age(db, stale, minutes=11)
    _age(db, expired, minutes=61)

    report = sweep.sweep(db, store, redis)
    assert (report.interrupted, report.expired) == (1, 1)
    db.refresh(stale)
    db.refresh(expired)
    assert (stale.status, stale.error_code) == (ScanStatus.FAILED, ErrorCode.INTERRUPTED)
    assert (expired.status, expired.error_code) == (ScanStatus.FAILED, ErrorCode.EXPIRED)
    assert db.scalars(select(StoredFile)).all() == []  # both quarantine files and keys gone
    assert _on_disk(store) == []


def test_sweep_removes_old_orphan_files_only(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    kept_scan = _upload(db, store, redis, user, synthetic.png())
    kept = store.path_for(_files(db, kept_scan, FileKind.QUARANTINE)[0].id)
    old_orphan = store.path_for(uuid.uuid4())
    new_orphan = store.path_for(uuid.uuid4())
    old_partial = store.path_for(uuid.uuid4()).with_suffix(".part")
    stranger = store.root / "ab" / "notes.txt"
    for path in (old_orphan, new_orphan, old_partial, stranger):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    two_hours_ago = time.time() - 7200
    for path in (kept, old_orphan, old_partial, stranger):
        os.utime(path, (two_hours_ago, two_hours_ago))

    assert sweep.sweep(db, store, redis).orphans_removed == 2
    assert kept.exists()  # has a row
    assert new_orphan.exists()  # may still be in a transaction that has not committed yet
    assert not old_orphan.exists()
    assert not old_partial.exists()
    assert stranger.exists()  # not one of ours


# ---------------------------------------------------------------- user-facing texts


def test_every_error_code_has_a_message() -> None:
    assert set(ErrorCode) <= set(ERROR_MESSAGES)


def test_rejections_and_failures() -> None:
    assert ErrorCode.NOT_MRI.is_rejection
    assert ErrorCode.ARCHIVE_UNSAFE.is_rejection
    assert not ErrorCode.TIMEOUT.is_rejection
    assert not ErrorCode.UNREADABLE.is_rejection


def test_upload_format_values_are_valid_child_arguments() -> None:
    assert {f.value for f in UploadFormat} == {
        "dicom",
        "dicom_zip",
        "nifti",
        "nifti_gz",
        "png",
        "jpeg",
    }

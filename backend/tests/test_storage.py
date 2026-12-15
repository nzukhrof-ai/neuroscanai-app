"""Encrypted file storage and the scans, stored_files and analyses tables (migration 0003)."""

import os
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT, Settings
from app.core.crypto import DecryptionError
from app.core.file_crypto import CHUNK_BYTES
from app.core.time import utcnow
from app.models import (
    Analysis,
    FileKind,
    MriSequence,
    Scan,
    ScanStatus,
    StoredFile,
    UploadFormat,
    User,
)
from app.services.storage import FileStore, FileTooLargeError
from tests.conftest import TEST_ENV

MASTER = bytes(range(32))
SECRET_TEXT = b"SYNTHETIC^PATIENT^NAME"


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def owner(db: Session) -> User:
    user = User(email="owner@example.com", password_hash="not-a-real-hash", consented_at=utcnow())
    db.add(user)
    db.flush()
    return user


@pytest.fixture
def scan(db: Session, owner: User) -> Scan:
    row = Scan(owner_id=owner.id, upload_format=UploadFormat.PNG, upload_bytes=10)
    db.add(row)
    db.flush()
    return row


def _write(
    store: FileStore,
    db: Session,
    scan: Scan,
    data: bytes,
    sequence: MriSequence | None = None,
) -> StoredFile:
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE, sequence=sequence
    ) as w:
        for start in range(0, len(data), 100_000):
            w.write(data[start : start + 100_000])
    assert w.stored is not None
    return w.stored


def _all_files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


# ---------------------------------------------------------------- storage


def test_write_and_read_back(store: FileStore, db: Session, scan: Scan) -> None:
    data = os.urandom(2 * CHUNK_BYTES + 17)
    stored = _write(store, db, scan, data)
    assert stored.plaintext_bytes == len(data)
    assert stored.kind is FileKind.IMAGE
    assert stored.owner_id == scan.owner_id
    assert b"".join(store.read_chunks(stored)) == data
    assert store.read_all(stored, max_bytes=len(data)) == data


def test_file_is_named_by_id_and_holds_no_plaintext(
    store: FileStore, db: Session, scan: Scan
) -> None:
    stored = _write(store, db, scan, SECRET_TEXT * 5000)
    files = _all_files(store.root)
    assert files == [store.path_for(stored.id)]
    assert files[0].name == f"{stored.id.hex}.enc"
    assert files[0].parent.name == stored.id.hex[:2]
    content = files[0].read_bytes()
    assert SECRET_TEXT not in content
    assert b"PATIENT" not in content


def test_the_data_key_is_stored_only_wrapped(store: FileStore, db: Session, scan: Scan) -> None:
    stored = _write(store, db, scan, b"x" * 100)
    # 1 version byte + 12 nonce + 32 key + 16 tag: an encrypted key, not a raw 32-byte key.
    assert len(stored.wrapped_key) == 61


def test_an_error_while_writing_leaves_no_file_and_no_row(
    store: FileStore, db: Session, scan: Scan
) -> None:
    with (
        pytest.raises(ValueError, match="upload stopped"),
        store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.QUARANTINE) as w,
    ):
        w.write(os.urandom(CHUNK_BYTES + 5))
        raise ValueError("upload stopped")
    assert _all_files(store.root) == []
    assert db.scalars(select(StoredFile)).all() == []


def test_read_all_refuses_more_than_allowed(store: FileStore, db: Session, scan: Scan) -> None:
    stored = _write(store, db, scan, b"x" * 1000)
    with pytest.raises(FileTooLargeError):
        store.read_all(stored, max_bytes=999)
    # The size in the row is not trusted on its own either.
    stored.plaintext_bytes = 10
    with pytest.raises(FileTooLargeError):
        store.read_all(stored, max_bytes=999)


def test_a_changed_file_on_disk_is_refused(store: FileStore, db: Session, scan: Scan) -> None:
    stored = _write(store, db, scan, b"x" * 1000)
    path = store.path_for(stored.id)
    damaged = bytearray(path.read_bytes())
    damaged[-1] ^= 0x01
    path.write_bytes(bytes(damaged))
    with pytest.raises(DecryptionError):
        store.read_all(stored, max_bytes=10_000)


def test_files_swapped_on_disk_are_refused(store: FileStore, db: Session, scan: Scan) -> None:
    first = _write(store, db, scan, b"first" * 100)
    second = _write(store, db, scan, b"second" * 100, MriSequence.T2)
    store.path_for(first.id).write_bytes(store.path_for(second.id).read_bytes())
    with pytest.raises(DecryptionError):
        store.read_all(first, max_bytes=10_000)


def test_another_master_key_cannot_read(store: FileStore, db: Session, scan: Scan) -> None:
    stored = _write(store, db, scan, b"x" * 100)
    other = FileStore(store.root, os.urandom(32))
    with pytest.raises(DecryptionError):
        other.read_all(stored, max_bytes=1000)


def test_delete_removes_row_and_file(store: FileStore, db: Session, scan: Scan) -> None:
    stored = _write(store, db, scan, b"x" * 100)
    store.delete(db, stored)
    assert db.scalars(select(StoredFile)).all() == []
    assert _all_files(store.root) == []


# ---------------------------------------------------------------- setting


def test_storage_dir_setting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("STORAGE_DIR", "")
    assert Settings(_env_file=None).storage_dir == REPO_ROOT / "storage"
    monkeypatch.setenv("STORAGE_DIR", "data/files")
    assert Settings(_env_file=None).storage_dir == REPO_ROOT / "data" / "files"
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    assert Settings(_env_file=None).storage_dir == tmp_path
    monkeypatch.delenv("STORAGE_DIR")
    assert Settings(_env_file=None).storage_dir == REPO_ROOT / "storage"


# ---------------------------------------------------------------- database


def test_scan_defaults(db: Session, scan: Scan) -> None:
    db.refresh(scan)
    assert scan.status is ScanStatus.QUEUED
    assert scan.input_type is None
    assert scan.burned_in_text_warning is False
    assert scan.error_code is None
    assert scan.finished_at is None
    assert scan.created_at.utcoffset() is not None


@pytest.mark.parametrize(
    "changes",
    [
        {"status": ScanStatus.FAILED, "finished_at": utcnow()},  # failed without a code
        {"error_code": "unreadable"},  # a code while still queued
        {"status": ScanStatus.DONE},  # finished without finished_at
        {"finished_at": utcnow()},  # finished_at while still queued
        {"upload_bytes": -1},
    ],
)
def test_scan_state_rules_are_enforced_by_the_database(
    db: Session, owner: User, changes: dict[str, object]
) -> None:
    values: dict[str, object] = {
        "owner_id": owner.id,
        "upload_format": UploadFormat.NIFTI_GZ,
        "upload_bytes": 1,
    }
    values.update(changes)
    db.add(Scan(**values))
    with pytest.raises(IntegrityError):
        db.flush()


def test_a_failed_scan_with_code_and_time_is_accepted(db: Session, owner: User) -> None:
    db.add(
        Scan(
            owner_id=owner.id,
            upload_format=UploadFormat.DICOM_ZIP,
            upload_bytes=1,
            status=ScanStatus.REJECTED,
            error_code="not_brain_mri",
            finished_at=utcnow(),
        )
    )
    db.flush()


def test_deleting_a_user_deletes_scans_files_keys_and_analyses(
    store: FileStore, db: Session, owner: User, scan: Scan
) -> None:
    _write(store, db, scan, b"x" * 100)
    db.add(Analysis(scan_id=scan.id, facts={"is_brain_mri": True}, model_name="mock-1"))
    db.flush()
    db.delete(owner)
    db.flush()
    db.expire_all()
    assert db.scalars(select(Scan)).all() == []
    assert db.scalars(select(StoredFile)).all() == []  # the wrapped keys are gone
    assert db.scalars(select(Analysis)).all() == []

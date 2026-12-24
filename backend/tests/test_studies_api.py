"""3D studies (D177): POST /scans/studies with the T1C, PUT /scans/{id}/sequences/t2 with the T2.
Format checks, owner-only access, the waiting state, the active-scan limit and the audit log."""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.cookies import CSRF_HEADER
from app.core.rate_limit import RedisContext
from app.models import FileKind, MriSequence, Scan, ScanStatus, StoredFile, UploadFormat
from app.schemas.scans import STUDY_MATCH_NOTICE, STUDY_WAIT_MINUTES, T2_NOTICE
from app.services import uploads
from app.services.storage import FileStore
from app.services.uploads import Refusal, UploadRefusedError
from app.worker.process import process_scan
from tests import synthetic
from tests.conftest import ApiFactory
from tests.helpers import OCTET, add_user, audit_events, upload_study
from tests.test_uploads_api import _add_scan, files_on_disk, queued_jobs, sign_in

T1C, T2 = synthetic.study_niftis()
MASTER = bytes(range(32))


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    return tmp_path / "storage"


@pytest.fixture
def client(make_api: ApiFactory, storage: Path) -> TestClient:
    return make_api(storage_dir=storage)


def start(api: TestClient, body: bytes = T1C) -> str:
    response = api.post("/scans/studies", content=body, headers=OCTET)
    assert response.status_code == 202, response.text
    return str(response.json()["scan_id"])


def add_t2(api: TestClient, scan_id: str, body: bytes = T2, sequence: str = "t2") -> int:
    return api.put(
        f"/scans/{scan_id}/sequences/{sequence}", content=body, headers=OCTET
    ).status_code


def quarantine(db: Session, scan_id: str) -> dict[MriSequence | None, StoredFile]:
    db.expire_all()
    files = db.scalars(
        select(StoredFile).where(
            StoredFile.scan_id == uuid.UUID(scan_id), StoredFile.kind == FileKind.QUARANTINE
        )
    )
    return {f.sequence: f for f in files}


def test_the_t1c_starts_a_study_that_waits_for_its_t2(
    client: TestClient, db: Session, redis: RedisContext
) -> None:
    sign_in(client, db)
    response = client.post("/scans/studies", content=T1C, headers=OCTET)
    assert response.status_code == 202
    scan_id = response.json()["scan_id"]
    assert response.json() == {"scan_id": scan_id, "status": "awaiting_files"}
    assert response.headers["Location"] == f"/scans/{scan_id}"
    assert queued_jobs(redis) == []  # nothing for the worker yet

    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "awaiting_files"
    assert body["study"] == {
        "sequences": ["t1c", "t2"],
        "waiting_for": ["t2"],
        "wait_minutes": STUDY_WAIT_MINUTES,
        "match_warning": None,
        "t2_warning": None,
    }
    [t1c] = quarantine(db, scan_id).values()
    assert (t1c.sequence, t1c.upload_format) == (MriSequence.T1C, UploadFormat.NIFTI_GZ)


def test_the_t2_completes_the_study_and_queues_it(
    client: TestClient, db: Session, redis: RedisContext
) -> None:
    sign_in(client, db)
    scan_id = start(client)
    t2_as_plain_nifti = synthetic.nifti(offset=1000.0)  # each file has its own format
    response = client.put(
        f"/scans/{scan_id}/sequences/t2", content=t2_as_plain_nifti, headers=OCTET
    )
    assert response.status_code == 202
    assert response.json() == {"scan_id": scan_id, "status": "queued"}
    assert queued_jobs(redis) == [uuid.UUID(scan_id)]
    files = quarantine(db, scan_id)
    assert {s: f.upload_format for s, f in files.items()} == {
        MriSequence.T1C: UploadFormat.NIFTI_GZ,
        MriSequence.T2: UploadFormat.NIFTI,
    }
    scan = db.get(Scan, uuid.UUID(scan_id))
    assert scan is not None
    assert scan.upload_bytes == len(T1C) + len(t2_as_plain_nifti)
    assert client.get(f"/scans/{scan_id}").json()["study"]["waiting_for"] == []

    # Twice is refused: the study is no longer waiting.
    assert add_t2(client, scan_id) == 409
    assert len(quarantine(db, scan_id)) == 2


def test_a_finished_nifti_study_says_the_match_could_not_be_checked(
    client: TestClient, db: Session, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = upload_study(client, T1C, T2)
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id))
    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "done"
    assert body["input_type"] == "3d_volume"
    assert body["study"]["match_warning"] == STUDY_MATCH_NOTICE
    assert body["study"]["t2_warning"] is None


def without_t2(api: TestClient, scan_id: str) -> int:
    return api.post(f"/scans/{scan_id}/sequences/t2/missing").status_code


def test_a_study_can_be_started_without_a_t2_and_says_so(
    client: TestClient, db: Session, storage: Path, redis: RedisContext
) -> None:
    sign_in(client, db)
    scan_id = start(client)
    response = client.post(f"/scans/{scan_id}/sequences/t2/missing")
    assert response.status_code == 202
    assert response.json() == {"scan_id": scan_id, "status": "queued"}
    assert queued_jobs(redis) == [uuid.UUID(scan_id)]
    [event] = [e for e in audit_events(db) if e.event_type == "scan.study_without_t2"]
    assert event.details == {"scan_id": scan_id}

    # The study no longer waits: neither a T2 nor a second start is taken.
    assert add_t2(client, scan_id) == 409
    assert without_t2(client, scan_id) == 409

    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id))
    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "done"
    assert T2_NOTICE == "T2 is empty or missing; the outline may be less accurate."
    assert body["study"] == {
        "sequences": ["t1c"],
        "waiting_for": [],
        "wait_minutes": STUDY_WAIT_MINUTES,
        "match_warning": None,
        "t2_warning": T2_NOTICE,
    }
    assert client.get(f"/scans/{scan_id}/image").status_code == 200
    assert client.get(f"/scans/{scan_id}/image/t2").status_code == 404


def test_an_empty_t2_has_the_same_warning(client: TestClient, db: Session, storage: Path) -> None:
    sign_in(client, db)
    scan_id = upload_study(client, T1C, synthetic.empty_t2())
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id))
    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "done"
    assert body["study"]["sequences"] == ["t1c", "t2"]
    assert body["study"]["t2_warning"] == T2_NOTICE


def test_only_the_owner_can_start_a_waiting_study_without_its_t2(
    make_api: ApiFactory, db: Session, storage: Path, redis: RedisContext
) -> None:
    owner = make_api(storage_dir=storage)
    assert without_t2(owner, str(uuid.uuid4())) == 401
    sign_in(owner, db, "owner@example.com")
    scan_id = start(owner)
    single = owner.post("/scans", content=synthetic.png(), headers=OCTET).json()["scan_id"]
    jobs = queued_jobs(redis)
    other = make_api(storage_dir=storage)
    sign_in(other, db, "other@example.com")
    for target in (scan_id, str(uuid.uuid4())):
        response = other.post(f"/scans/{target}/sequences/t2/missing")
        assert response.status_code == 404
        assert response.json() == {"detail": "3D study not found."}
    assert without_t2(owner, single) == 404  # a single upload is not a study
    del owner.headers[CSRF_HEADER]
    assert without_t2(owner, scan_id) == 403
    db.expire_all()
    scan = db.get(Scan, uuid.UUID(scan_id))
    assert scan is not None
    assert scan.status is ScanStatus.AWAITING_FILES
    assert queued_jobs(redis) == jobs


def test_a_matched_dicom_study_has_no_match_warning(
    client: TestClient, db: Session, storage: Path
) -> None:
    sign_in(client, db)
    t1c = synthetic.series_zip(synthetic.dicom_series(5))
    t2 = synthetic.series_zip(synthetic.t2_series(5))
    scan_id = upload_study(client, t1c, t2)
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id))
    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "done"
    assert body["study"]["match_warning"] is None


@pytest.mark.parametrize(
    "body",
    [
        synthetic.png(),
        synthetic.jpeg(),
        synthetic.dicom_slice(),  # one DICOM file is one slice: a series comes as a zip
    ],
)
def test_files_that_cannot_hold_a_volume_are_refused(
    client: TestClient, db: Session, storage: Path, redis: RedisContext, body: bytes
) -> None:
    sign_in(client, db)
    response = client.post("/scans/studies", content=body, headers=OCTET)
    assert response.status_code == 415
    assert "A 3D study takes NIfTI" in response.json()["detail"]
    assert db.scalars(select(Scan)).all() == []
    assert files_on_disk(storage) == []

    scan_id = start(client)
    assert add_t2(client, scan_id, body) == 415
    assert set(quarantine(db, scan_id)) == {MriSequence.T1C}  # still waiting, nothing added
    assert queued_jobs(redis) == []


@pytest.mark.parametrize(("sequence", "code"), [("t1c", 400), ("flair", 400), ("t3", 422)])
def test_only_the_t2_can_follow_the_t1c(
    client: TestClient, db: Session, sequence: str, code: int
) -> None:
    sign_in(client, db)
    scan_id = start(client)
    assert add_t2(client, scan_id, sequence=sequence) == code
    assert set(quarantine(db, scan_id)) == {MriSequence.T1C}


def test_another_users_study_looks_exactly_like_a_missing_one(
    make_api: ApiFactory, db: Session, storage: Path
) -> None:
    owner = make_api(storage_dir=storage)
    sign_in(owner, db, "owner@example.com")
    scan_id = start(owner)
    single = owner.post("/scans", content=synthetic.png(), headers=OCTET).json()["scan_id"]

    other = make_api(storage_dir=storage)
    sign_in(other, db, "other@example.com")
    for target in (scan_id, str(uuid.uuid4())):
        response = other.put(f"/scans/{target}/sequences/t2", content=T2, headers=OCTET)
        assert response.status_code == 404
        assert response.json() == {"detail": "3D study not found."}
    assert set(quarantine(db, scan_id)) == {MriSequence.T1C}
    # The owner's own single upload is not a study either.
    assert add_t2(owner, single) == 404


def test_a_waiting_study_holds_a_slot_but_its_t2_does_not_need_one(
    client: TestClient, db: Session
) -> None:
    user = sign_in(client, db)
    _add_scan(db, user, ScanStatus.QUEUED)
    scan_id = start(client)  # the second of two slots
    response = client.post("/scans/studies", content=T1C, headers=OCTET)
    assert response.status_code == 429
    assert client.post("/scans", content=synthetic.png(), headers=OCTET).status_code == 429
    assert add_t2(client, scan_id) == 202  # completes the study in the slot it already holds


def test_a_waiting_study_is_listed_as_active_and_can_be_deleted(
    client: TestClient, db: Session, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = start(client)
    summary = client.get("/scans/summary", params={"since": "2000-01-01T00:00:00+00:00"})
    assert summary.json()["active"] == 1
    listed = client.get("/scans", params={"status": "active"}).json()["scans"]
    assert [s["id"] for s in listed] == [scan_id]
    assert listed[0]["status"] == "awaiting_files"

    assert client.delete(f"/scans/{scan_id}").status_code == 204
    assert db.scalars(select(StoredFile)).all() == []
    assert files_on_disk(storage) == []
    assert add_t2(client, scan_id) == 404


def test_each_file_of_a_study_is_in_the_audit_log_with_its_sequence(
    client: TestClient, db: Session
) -> None:
    sign_in(client, db)
    scan_id = upload_study(client, T1C, T2)
    uploads_logged = [e.details for e in audit_events(db) if e.event_type == "scan.uploaded"]
    assert uploads_logged == [
        {"scan_id": scan_id, "format": "nifti_gz", "bytes": len(T1C), "sequence": "t1c"},
        {"scan_id": scan_id, "format": "nifti_gz", "bytes": len(T2), "sequence": "t2"},
    ]


def test_a_sequence_that_arrived_meanwhile_is_refused_under_the_lock(
    db: Session, storage: Path, redis: RedisContext
) -> None:
    """Two T2 uploads at once: the second finds the first under the scan's lock (service level,
    since over HTTP the first one also moves the study on to queued)."""
    user = add_user(db)
    store = FileStore(storage, MASTER)
    accepted = uploads.start_study(db, store, user=user, chunks=iter([T1C]), declared_bytes=None)
    with store.create(
        db,
        owner_id=user.id,
        scan_id=accepted.scan_id,
        kind=FileKind.QUARANTINE,
        sequence=MriSequence.T2,
        upload_format=UploadFormat.NIFTI_GZ,
    ) as out:
        out.write(T2)
    db.commit()
    with pytest.raises(UploadRefusedError) as refused:
        uploads.add_sequence(
            db,
            store,
            redis,
            user=user,
            scan_id=accepted.scan_id,
            sequence=MriSequence.T2,
            chunks=iter([T2]),
            declared_bytes=None,
        )
    assert refused.value.reason is Refusal.SEQUENCE_PRESENT
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    assert scan.status is ScanStatus.AWAITING_FILES
    assert len(quarantine(db, str(accepted.scan_id))) == 2  # the refused file was not kept


def test_study_uploads_need_the_csrf_token(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    scan_id = start(client)
    del client.headers[CSRF_HEADER]
    assert client.post("/scans/studies", content=T1C, headers=OCTET).status_code == 403
    assert add_t2(client, scan_id) == 403
    assert set(quarantine(db, scan_id)) == {MriSequence.T1C}

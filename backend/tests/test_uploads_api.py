"""POST /scans and GET /scans/{id}: type and size checks, quarantine, limits, owner-only access."""

import json
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect, Request

from app.api.cookies import CSRF_HEADER
from app.core.rate_limit import Limit, RateLimiter, RedisContext
from app.core.time import utcnow
from app.inference.contract import FactsCard, Finding, Hemisphere, TumorLabel
from app.models import (
    Analysis,
    FileKind,
    InputType,
    Scan,
    ScanStatus,
    StoredFile,
    UploadFormat,
    User,
)
from app.schemas.scans import (
    BURNED_IN_NOTICE,
    DISCLAIMER,
    ERROR_MESSAGES,
    UNCERTAIN_NOTICE,
    is_uncertain,
)
from app.services import job_queue, uploads
from app.services.storage import FileStore
from app.services.uploads import Refusal, UploadRefusedError
from app.worker.process import process_scan
from tests import synthetic
from tests.conftest import ApiFactory
from tests.fake_two_d import FakeTwoD
from tests.helpers import NO_3D, PASSWORD, add_user, audit_events

OCTET = {"Content-Type": "application/octet-stream"}
SECRET = b"SYNTHETIC^PATIENT^NAME"
PNG = b"\x89PNG\r\n\x1a\n" + SECRET * 50
DICOM = bytes(128) + b"DICM" + SECRET * 50
MASTER = bytes(range(32))


@pytest.fixture
def storage(tmp_path: Path) -> Path:
    return tmp_path / "storage"


@pytest.fixture
def client(make_api: ApiFactory, storage: Path) -> TestClient:
    return make_api(storage_dir=storage)


def sign_in(api: TestClient, db: Session, email: str = "clinician@example.com") -> User:
    user = add_user(db, email)
    assert api.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return user


def upload(api: TestClient, body: bytes | Iterator[bytes], **headers: str) -> httpx2.Response:
    return api.post("/scans", content=body, headers={**OCTET, **headers})


def files_on_disk(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


def queued_jobs(redis: RedisContext) -> list[uuid.UUID | None]:
    raw: list[str] = redis.client.lrange(job_queue.queue_key(redis), 0, -1)  # type: ignore[assignment]
    return [job_queue.decode_job(item) for item in raw]


def nothing_kept(db: Session, storage: Path, redis: RedisContext) -> bool:
    return (
        db.scalars(select(Scan)).all() == []
        and db.scalars(select(StoredFile)).all() == []
        and files_on_disk(storage) == []
        and queued_jobs(redis) == []
    )


def chunked(data: bytes, size: int = 65536) -> Iterator[bytes]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


# ---------------------------------------------------------------- accepted upload


def test_upload_is_encrypted_into_quarantine_and_queued(
    client: TestClient, db: Session, storage: Path, redis: RedisContext
) -> None:
    user = sign_in(client, db)
    response = client.post("/scans", content=PNG, headers=OCTET)
    assert response.status_code == 202
    body = response.json()
    scan_id = uuid.UUID(body["scan_id"])
    assert body["status"] == "queued"
    assert response.headers["location"] == f"/scans/{scan_id}"

    scan = db.get(Scan, scan_id)
    assert scan is not None
    assert scan.owner_id == user.id
    assert scan.status is ScanStatus.QUEUED
    assert scan.upload_format is UploadFormat.PNG
    assert scan.upload_bytes == len(PNG)

    stored = db.scalars(select(StoredFile).where(StoredFile.scan_id == scan_id)).one()
    assert stored.kind is FileKind.QUARANTINE
    assert stored.owner_id == user.id
    assert FileStore(storage, MASTER).read_all(stored, max_bytes=10**6) == PNG

    disk = files_on_disk(storage)
    assert len(disk) == 1
    assert SECRET not in disk[0].read_bytes()  # no plaintext on disk, ever

    assert queued_jobs(redis) == [scan_id]
    event = audit_events(db)[-1]
    assert event.event_type == "scan.uploaded"
    assert event.actor_user_id == user.id
    assert event.details == {"scan_id": str(scan_id), "format": "png", "bytes": len(PNG)}


def test_streamed_upload_without_content_length(
    client: TestClient, db: Session, storage: Path
) -> None:
    sign_in(client, db)
    data = PNG + os.urandom(3 * 1024 * 1024)
    response = upload(client, chunked(data, 7000))
    assert response.status_code == 202
    stored = db.scalars(select(StoredFile)).one()
    assert FileStore(storage, MASTER).read_all(stored, max_bytes=10**8) == data


# ---------------------------------------------------------------- refused uploads


@pytest.mark.parametrize(
    "body",
    [b"MZ\x90\x00" + bytes(1000), b"plain text, not a scan" * 30, b"%PDF-1.7" + bytes(500)],
)
def test_unsupported_types_are_refused_and_nothing_is_kept(
    client: TestClient, db: Session, storage: Path, redis: RedisContext, body: bytes
) -> None:
    sign_in(client, db)
    response = client.post("/scans", content=body, headers=OCTET)
    assert response.status_code == 415
    assert "not supported" in response.json()["detail"]
    assert nothing_kept(db, storage, redis)


@pytest.mark.parametrize(
    ("body", "name"),
    [
        (synthetic.dicom_slice(), "DICOM"),
        (synthetic.series_zip([synthetic.dicom_slice()]), "DICOM"),  # one slice in a zip, too
        (synthetic.series_zip(synthetic.dicom_series(3)), "DICOM"),
        (synthetic.nifti(), "NIfTI"),
        (synthetic.gz(synthetic.nifti()), "NIfTI"),
    ],
)
def test_a_2d_analysis_takes_png_and_jpeg_only(
    client: TestClient, db: Session, storage: Path, redis: RedisContext, body: bytes, name: str
) -> None:
    """D192. Refused from the first bytes; nothing is stored or queued."""
    sign_in(client, db)
    response = client.post("/scans", content=body, headers=OCTET)
    assert response.status_code == 415
    assert response.json()["detail"] == (
        f"For 2D, upload a PNG or JPEG. {name} scans go under 3D study."
    )
    assert nothing_kept(db, storage, redis)
    for picture in (synthetic.png(), synthetic.jpeg()):
        assert client.post("/scans", content=picture, headers=OCTET).status_code == 202


def test_a_scan_disguised_by_its_name_is_still_judged_by_its_bytes(
    client: TestClient, db: Session, storage: Path, redis: RedisContext
) -> None:
    sign_in(client, db)
    response = client.post(
        "/scans",
        content=b"MZ\x90\x00" + bytes(1000),
        headers={**OCTET, "Content-Disposition": 'attachment; filename="brain.dcm"'},
    )
    assert response.status_code == 415
    assert nothing_kept(db, storage, redis)


def test_empty_upload_is_refused(
    client: TestClient, db: Session, storage: Path, redis: RedisContext
) -> None:
    sign_in(client, db)
    response = client.post("/scans", content=b"", headers=OCTET)
    assert response.status_code == 400
    assert nothing_kept(db, storage, redis)


@pytest.mark.parametrize("content_type", ["multipart/form-data; boundary=x", "image/png", ""])
def test_only_raw_octet_stream_bodies_are_accepted(
    client: TestClient, db: Session, storage: Path, redis: RedisContext, content_type: str
) -> None:
    sign_in(client, db)
    response = client.post("/scans", content=PNG, headers={"Content-Type": content_type})
    assert response.status_code == 415
    assert nothing_kept(db, storage, redis)


def test_2d_image_over_its_limit_is_cut_off_while_streaming(
    client: TestClient,
    db: Session,
    storage: Path,
    redis: RedisContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(uploads, "MAX_2D_BYTES", 1024 * 1024)
    sign_in(client, db)
    exactly = PNG + bytes(1024 * 1024 - len(PNG))
    assert upload(client, chunked(exactly)).status_code == 202
    db.execute(delete(Scan))  # make room under the active-scan limit
    db.commit()

    response = upload(client, chunked(exactly + b"\x00"))
    assert response.status_code == 413
    assert response.json()["detail"] == "Image is larger than 1 MB. Upload a smaller image."
    # Only the first (accepted) upload's file was ever completed, and its rows went with the scan.
    assert len(files_on_disk(storage)) == 1
    assert db.scalars(select(Scan)).all() == []


def test_3d_file_over_its_limit_is_refused(
    client: TestClient,
    db: Session,
    storage: Path,
    redis: RedisContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(uploads, "MAX_3D_BYTES", 2 * 1024 * 1024)
    sign_in(client, db)
    series = b"PK\x03\x04" + bytes(2 * 1024 * 1024)  # 3D files go into a study
    response = client.post("/scans/studies", content=chunked(series), headers=OCTET)
    assert response.status_code == 413
    assert "larger than 2 MB" in response.json()["detail"]
    assert nothing_kept(db, storage, redis)


def test_declared_length_over_the_limit_is_refused_before_reading(
    db: Session, redis: RedisContext, storage: Path
) -> None:
    user = add_user(db)
    limiter = RateLimiter(redis)
    with pytest.raises(UploadRefusedError) as info:
        uploads.check_before_reading(
            db, limiter, user=user, ip="198.51.100.7", declared_bytes=uploads.MAX_3D_BYTES + 1
        )
    assert info.value.reason is Refusal.TOO_LARGE_3D

    def never_read() -> Iterator[bytes]:
        yield PNG
        raise AssertionError("the body was read past the header")

    with pytest.raises(UploadRefusedError) as info:
        uploads.receive(
            db,
            FileStore(storage, MASTER),
            redis,
            user=user,
            chunks=never_read(),
            declared_bytes=uploads.MAX_2D_BYTES + 1,
        )
    assert info.value.reason is Refusal.TOO_LARGE_2D
    assert nothing_kept(db, storage, redis)


def test_invalid_content_length_is_refused(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    response = client.post("/scans", content=PNG, headers={**OCTET, "Content-Length": "12x"})
    assert response.status_code == 400


# ---------------------------------------------------------------- limits


def _add_scan(db: Session, user: User, status: ScanStatus = ScanStatus.QUEUED) -> Scan:
    finished = status in (ScanStatus.DONE, ScanStatus.FAILED, ScanStatus.REJECTED)
    scan = Scan(
        owner_id=user.id,
        upload_format=UploadFormat.PNG,
        upload_bytes=1,
        status=status,
        error_code="unreadable" if status in (ScanStatus.FAILED, ScanStatus.REJECTED) else None,
        finished_at=utcnow() if finished else None,
    )
    db.add(scan)
    db.commit()
    return scan


def test_at_most_two_scans_waiting_or_running_per_user(
    client: TestClient, db: Session, storage: Path
) -> None:
    user = sign_in(client, db)
    _add_scan(db, user, ScanStatus.QUEUED)
    _add_scan(db, user, ScanStatus.PROCESSING)
    response = client.post("/scans", content=PNG, headers=OCTET)
    assert response.status_code == 429
    assert "2 scans waiting or being analysed" in response.json()["detail"]
    assert files_on_disk(storage) == []

    # Finished scans do not count.
    db.execute(delete(Scan))
    _add_scan(db, user, ScanStatus.DONE)
    _add_scan(db, user, ScanStatus.FAILED)
    _add_scan(db, user, ScanStatus.QUEUED)
    assert client.post("/scans", content=PNG, headers=OCTET).status_code == 202


def test_the_limit_is_checked_again_after_the_upload(
    db: Session, redis: RedisContext, storage: Path
) -> None:
    """Two parallel uploads can both pass the first check; the second check (with the user row
    locked) catches the one that finishes last."""
    user = add_user(db)

    def slow_upload() -> Iterator[bytes]:
        yield PNG
        _add_scan(db, user)  # meanwhile, other uploads by the same user finish
        _add_scan(db, user)
        yield b"\x00" * 100

    with pytest.raises(UploadRefusedError) as info:
        uploads.receive(
            db,
            FileStore(storage, MASTER),
            redis,
            user=user,
            chunks=slow_upload(),
            declared_bytes=None,
        )
    assert info.value.reason is Refusal.TOO_MANY_ACTIVE
    assert db.scalars(select(StoredFile)).all() == []
    assert files_on_disk(storage) == []
    assert len(db.scalars(select(Scan)).all()) == 2  # only the two parallel ones


def test_uploads_are_rate_limited_per_account(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uploads, "UPLOADS_PER_USER", Limit("upload-user", 2, 3600))
    monkeypatch.setattr(uploads, "MAX_ACTIVE_SCANS_PER_USER", 10)
    sign_in(client, db)
    assert client.post("/scans", content=PNG, headers=OCTET).status_code == 202
    assert client.post("/scans", content=PNG, headers=OCTET).status_code == 202
    response = client.post("/scans", content=PNG, headers=OCTET)
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_upload_survives_redis_failing_after_the_scan_is_stored(
    db: Session, redis: RedisContext, storage: Path
) -> None:
    user = add_user(db)
    unreachable = RedisContext(
        Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2)
    )
    accepted = uploads.receive(
        db,
        FileStore(storage, MASTER),
        unreachable,
        user=user,
        chunks=iter([PNG]),
        declared_bytes=len(PNG),
    )
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    assert scan.status is ScanStatus.QUEUED  # the worker's sweep will queue it


# ---------------------------------------------------------------- access


def test_upload_needs_a_signed_in_user(client: TestClient, storage: Path) -> None:
    assert client.post("/scans", content=PNG, headers=OCTET).status_code == 401
    assert files_on_disk(storage) == []


def test_upload_needs_the_csrf_token(client: TestClient, db: Session, storage: Path) -> None:
    sign_in(client, db)
    del client.headers[CSRF_HEADER]
    assert client.post("/scans", content=PNG, headers=OCTET).status_code == 403
    assert files_on_disk(storage) == []


def test_status_of_own_scan(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    scan_id = client.post("/scans", content=PNG, headers=OCTET).json()["scan_id"]
    response = client.get(f"/scans/{scan_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == scan_id
    assert body["status"] == "queued"
    assert body["upload_format"] == "png"
    assert body["facts"] is None
    assert body["error"] is None
    assert body["uncertain"] is None
    assert body["disclaimer"] == DISCLAIMER


def test_another_users_scan_looks_exactly_like_a_missing_one(
    make_api: ApiFactory, db: Session, storage: Path
) -> None:
    owner_api = make_api(storage_dir=storage)
    sign_in(owner_api, db, "owner@example.com")
    scan_id = owner_api.post("/scans", content=PNG, headers=OCTET).json()["scan_id"]

    other_api = make_api(storage_dir=storage)
    sign_in(other_api, db, "other@example.com")
    theirs = other_api.get(f"/scans/{scan_id}")
    missing = other_api.get(f"/scans/{uuid.uuid4()}")
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json() == {"detail": "Scan not found."}


def test_status_needs_a_signed_in_user(client: TestClient) -> None:
    assert client.get(f"/scans/{uuid.uuid4()}").status_code == 401


def test_analyzer_info_says_2d_and_3d_are_real(client: TestClient, db: Session) -> None:
    assert client.get("/scans/analyzer").status_code == 401
    sign_in(client, db)
    assert client.get("/scans/analyzer").json() == {
        "image_2d": {
            "name": "gate2-cls4-seg2d-crop-v1",
            "mock": False,
            "files": [],
            "gate": None,
            **NO_3D,
        },
        "volume_3d": {
            "name": "nnunet3d-cls3d-v1",
            "mock": False,
            "files": [],
            "gate": None,
            **NO_3D,
        },
    }


def test_analyzer_info_follows_the_registry(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.inference import registry
    from app.inference.mock import MockAnalyzer

    class RealModel(MockAnalyzer):  # stands in for the real 3D model
        name = "real-3d"
        is_mock = False

    monkeypatch.setitem(registry.ANALYZERS, RealModel.name, RealModel)
    monkeypatch.setitem(registry.ANALYZER_FOR, InputType.VOLUME_3D, RealModel.name)
    sign_in(client, db)
    assert client.get("/scans/analyzer").json()["volume_3d"] == {
        "name": "real-3d",
        "mock": False,
        "files": [],
        "gate": None,
        **NO_3D,
    }


def test_status_shows_fixed_messages_and_notices(client: TestClient, db: Session) -> None:
    user = sign_in(client, db)
    rejected = _add_scan(db, user, ScanStatus.REJECTED)
    rejected.error_code = "not_brain_mri"
    db.commit()
    body = client.get(f"/scans/{rejected.id}").json()
    assert body["error"] == ERROR_MESSAGES["not_brain_mri"]

    failed = _add_scan(db, user, ScanStatus.FAILED)  # code "unreadable"
    assert client.get(f"/scans/{failed.id}").json()["error"] == ERROR_MESSAGES["unreadable"]
    failed.error_code = "code_from_a_newer_version"
    db.commit()
    assert "could not be processed" in client.get(f"/scans/{failed.id}").json()["error"]

    done = _add_scan(db, user, ScanStatus.DONE)
    done.burned_in_text_warning = True
    facts = {
        "input_type": "2d_image",
        "is_brain_mri": True,
        "tumor_present": False,
        "tumor_type": {"label": "no_tumor", "confidence": 0.61, "uncertain": True},
        "hemisphere": None,
        "regions": [],
        "volume_ml": None,
        "mask_file": None,
    }
    db.add(Analysis(scan_id=done.id, facts=facts, model_name="mock-1"))
    db.commit()
    body = client.get(f"/scans/{done.id}").json()
    assert body["facts"] == facts
    assert body["uncertain"] == UNCERTAIN_NOTICE
    assert body["burned_in_text_warning"] == BURNED_IN_NOTICE
    assert body["orientation_warning"] is None
    done.orientation_missing = True
    db.commit()
    body = client.get(f"/scans/{done.id}").json()
    assert body["orientation_warning"] == (
        "This file does not record its orientation, so location cannot be verified."
    )
    assert body["disclaimer"] == DISCLAIMER


def test_status_returns_the_whole_facts_card_from_the_worker(
    client: TestClient, db: Session, storage: Path
) -> None:
    """Upload, run the real worker step (real child, a stand-in for the 2D models), read the
    result."""
    sign_in(client, db)
    scan_id = client.post("/scans", content=synthetic.png(), headers=OCTET).json()["scan_id"]
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id), two_d=FakeTwoD())

    body = client.get(f"/scans/{scan_id}").json()
    assert body["status"] == "done"
    assert body["input_type"] == "2d_image"
    card = FactsCard.model_validate_json(json.dumps(body["facts"]))
    assert list(body["facts"]) == list(FactsCard.model_fields)
    assert card.hemisphere in (None, Hemisphere.CANNOT_VERIFY)  # 2D: never a side
    assert card.mask_file is not None  # the outline (D185)
    assert body["uncertain"] == (UNCERTAIN_NOTICE if is_uncertain(card) else None)
    assert body["disclaimer"] == DISCLAIMER
    analyzer = body["analyzer"]
    assert (analyzer["name"], analyzer["mock"]) == ("gate2-cls4-seg2d-crop-v1", False)
    assert [f["model"] for f in analyzer["files"]] == ["gate2-resnet18", "cls4-convnext-tiny"]
    assert analyzer["gate"] == {"probability": 0.9991, "threshold": 0.9975519776344299}

    # The outline's share of the image, and only the crop model's types: cls4's own guess of the
    # type (meningioma 0.97 here) must not reach the page in any form (D187).
    assert analyzer["outline_area_percent"] == 2.5
    assert [c["label"] for c in analyzer["classes"]] == ["glioma", "meningioma", "pituitary"]
    assert "0.973" not in json.dumps(body) and "presence" not in json.dumps(body)
    assert (body["refusal"], body["uncertain_reason"]) == (None, None)
    assert body["test_banner"] is None  # a new report is checked by the real checker (D197)

    blank = client.post("/scans", content=synthetic.png(blank=True), headers=OCTET).json()
    refusing = FakeTwoD(finding=Finding(is_brain_mri=False), gate_probability=0.08)
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(blank["scan_id"]), two_d=refusing)
    body = client.get(f"/scans/{blank['scan_id']}").json()
    assert body["status"] == "rejected"
    assert body["error"] == ERROR_MESSAGES["not_brain_mri"]
    assert body["facts"]["is_brain_mri"] is False
    assert body["uncertain"] is None
    assert body["refusal"] == "not_brain_mri"
    assert body["analyzer"]["gate"]["probability"] == 0.08
    # The kept image can be opened; there is no mask.
    image = client.get(f"/scans/{blank['scan_id']}/image")
    assert image.status_code == 200
    assert image.content.startswith(b"\x89PNG")
    assert client.get(f"/scans/{blank['scan_id']}/mask").status_code == 404


def test_a_skull_stripped_image_is_refused_in_words_and_can_be_looked_at(
    client: TestClient, db: Session, storage: Path
) -> None:
    sign_in(client, db)
    scan_id = client.post("/scans", content=synthetic.png(), headers=OCTET).json()["scan_id"]
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id), two_d=FakeTwoD(finding=None))
    body = client.get(f"/scans/{scan_id}").json()
    assert (body["status"], body["refusal"]) == ("rejected", "skull_stripped")
    assert body["error"] == (
        "This image appears skull-stripped. The 2D models were trained on images that include the "
        "skull. Please upload the 3D scan, or have a specialist review it."
    )
    assert (body["facts"], body["analyzer"], body["uncertain"]) == (None, None, None)
    assert client.get(f"/scans/{scan_id}/image").status_code == 200
    assert client.get(f"/scans/{scan_id}/mask").status_code == 404
    assert client.post(f"/scans/{scan_id}/report").status_code == 409


@pytest.mark.parametrize(
    ("finding", "presence", "reason"),
    [
        (
            Finding(is_brain_mri=True, label=TumorLabel.CANNOT_DETERMINE, always_uncertain=True),
            "not_outlined",
            "A tumor is suspected but could not be outlined, so its type cannot be determined.",
        ),
        (
            Finding(
                is_brain_mri=True,
                label=TumorLabel.PITUITARY,
                confidence=0.98,
                always_uncertain=True,
            ),
            "checks_disagree",
            "The two checks disagree: the check of the whole image found no tumor, but an area "
            "was outlined as one.",
        ),
    ],
)
def test_the_reason_for_uncertain_is_given(
    client: TestClient,
    db: Session,
    storage: Path,
    finding: Finding,
    presence: str,
    reason: str,
) -> None:
    sign_in(client, db)
    scan_id = client.post("/scans", content=synthetic.png(), headers=OCTET).json()["scan_id"]
    two_d = FakeTwoD(finding=finding, presence=presence)
    process_scan(db, FileStore(storage, MASTER), uuid.UUID(scan_id), two_d=two_d)
    body = client.get(f"/scans/{scan_id}").json()
    assert (body["uncertain"], body["uncertain_reason"]) == (UNCERTAIN_NOTICE, reason)
    assert body["facts"]["tumor_type"]["label"] == finding.label
    assert body["facts"]["tumor_type"]["confidence"] == finding.confidence
    disagree = presence == "checks_disagree"
    assert body["checks_disagree"] == (
        {
            "headline": "Checks disagree: possible abnormal area. Specialist review required.",
            "resembles": "Outline resembles: pituitary",
        }
        if disagree
        else None
    )
    # In the user's list too, without a confidence: there is none, or the checks disagree (D191).
    [listed] = client.get("/scans").json()["scans"]
    assert listed["result"] == {
        "label": finding.label,
        "confidence": None,
        "uncertain": True,
        "checks_disagree": disagree,
    }
    # The confidence is in the audit log.
    [finished] = [e for e in audit_events(db) if e.event_type == "scan.finished"]
    assert finished.details.get("type") == ("glioma 0.91000" if disagree else None)


def test_audit_details_hold_no_file_content_or_names(client: TestClient, db: Session) -> None:
    sign_in(client, db)
    client.post(
        "/scans",
        content=PNG,
        headers={**OCTET, "Content-Disposition": 'attachment; filename="Doe_John_MRI.png"'},
    )
    text = json.dumps([e.details for e in audit_events(db)])
    assert "Doe" not in text
    assert "SYNTHETIC" not in text


# ---------------------------------------------------------------- cancelled upload


def test_a_cancelled_upload_leaves_nothing_behind(
    client: TestClient,
    db: Session,
    storage: Path,
    redis: RedisContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The browser's Cancel button closes the connection in the middle of the file. The test client
    raises unhandled errors, so this also shows that a cancel is not one."""
    sign_in(client, db)
    files_while_reading: list[int] = []

    async def cut_off(_: Request) -> AsyncIterator[bytes]:
        yield PNG
        yield bytes(2 * uploads.MB)
        files_while_reading.append(len(files_on_disk(storage)))
        raise ClientDisconnect

    monkeypatch.setattr(Request, "stream", cut_off)
    assert upload(client, PNG).status_code == 400
    assert files_while_reading == [1]  # it really was half written
    assert nothing_kept(db, storage, redis)

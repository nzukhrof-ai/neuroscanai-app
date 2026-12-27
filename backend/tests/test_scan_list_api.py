"""GET /scans (history), GET /scans/summary (dashboard) and DELETE /scans/{id}."""

import threading
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.api.scans import SCAN_NOT_FOUND
from app.core.rate_limit import RateLimiter, RedisContext
from app.core.time import utcnow
from app.inference.contract import Finding, TumorLabel, build_facts_card
from app.models import (
    Analysis,
    FileKind,
    InputType,
    ReportRecord,
    ReportStatus,
    Scan,
    ScanStatus,
    StoredFile,
    UploadFormat,
    User,
)
from app.reports.mock import MockReportWriter
from app.services import reports as report_service
from app.services import scans as scan_service
from app.services.storage import FileStore
from app.worker.process import process_scan
from app.worker.report_job import process_report
from tests import synthetic
from tests.conftest import ApiFactory
from tests.helpers import NO_3D, PASSWORD, add_user, audit_events

MASTER = bytes(range(32))


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


def sign_in(api: TestClient, db: Session, email: str = "clinician@example.com") -> User:
    user = add_user(db, email)
    assert api.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return user


def add_scan(
    db: Session,
    user: User,
    status: ScanStatus = ScanStatus.DONE,
    *,
    label: TumorLabel = TumorLabel.GLIOMA,
    confidence: float = 0.9,
    days_old: float = 0,
) -> Scan:
    finished = status not in (ScanStatus.QUEUED, ScanStatus.PROCESSING)
    scan = Scan(
        owner_id=user.id,
        upload_format=UploadFormat.PNG,
        input_type=InputType.IMAGE_2D if finished else None,
        upload_bytes=1,
        status=status,
        error_code="unreadable" if status in (ScanStatus.FAILED, ScanStatus.REJECTED) else None,
        created_at=utcnow() - timedelta(days=days_old),
        finished_at=utcnow() if finished else None,
    )
    db.add(scan)
    db.flush()
    if status is ScanStatus.DONE:
        tumor = label is not TumorLabel.NO_TUMOR
        card = build_facts_card(
            InputType.IMAGE_2D,
            Finding(is_brain_mri=True, label=label, confidence=confidence),
            mask_id=uuid.uuid4() if tumor else None,
            uncertain_threshold=0.7,
            orientation_missing=False,
        )
        db.add(Analysis(scan_id=scan.id, facts=card.model_dump(mode="json"), model_name="mock-1"))
    db.commit()
    return scan


def ids(client: TestClient, query: str = "") -> list[str]:
    response = client.get(f"/scans{query}")
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["scans"]]


# ---------------------------------------------------------------- the list


def test_the_list_is_newest_first_and_only_your_own(client: TestClient, db: Session) -> None:
    add_scan(db, add_user(db, "other@example.com"))
    user = sign_in(client, db)
    old, new = add_scan(db, user, days_old=2), add_scan(db, user)
    body = client.get("/scans").json()
    assert [item["id"] for item in body["scans"]] == [str(new.id), str(old.id)]
    assert (body["total"], body["next"]) == (2, None)
    assert body["scans"][0] == {
        "id": str(new.id),
        "status": "done",
        "upload_format": "png",
        "input_type": "2d_image",
        "result": {
            "label": "glioma",
            "confidence": 0.9,
            "uncertain": False,
            "checks_disagree": False,
        },
        "analyzer": {"name": "mock-1", "mock": True, "files": [], "gate": None, **NO_3D},
        "report": None,
        "patient_id": None,  # not asked for (D208)
        "created_at": body["scans"][0]["created_at"],
        "finished_at": body["scans"][0]["finished_at"],
    }


def test_signed_out_gets_nothing(client: TestClient) -> None:
    assert client.get("/scans").status_code == 401
    assert client.get("/scans/summary", params={"since": "2026-12-01T00:00:00Z"}).status_code == 401
    assert client.get("/scans/dashboard").status_code == 401
    assert client.delete(f"/scans/{uuid.uuid4()}").status_code == 401


def test_pages_hold_every_scan_once_also_when_one_is_deleted(
    client: TestClient, db: Session
) -> None:
    user = sign_in(client, db)
    now = utcnow()
    scans = [add_scan(db, user) for _ in range(5)]
    expected = sorted(str(scan.id) for scan in scans)
    for scan in scans:
        scan.created_at = now  # equal times: the id decides the order
    db.commit()
    first = client.get("/scans?limit=2").json()
    assert first["total"] == 5
    seen = [item["id"] for item in first["scans"]]
    assert client.delete(f"/scans/{seen[-1]}").status_code == 204  # the one the cursor points at
    second = client.get("/scans", params={"limit": 2, "after": first["next"]}).json()
    third = client.get("/scans", params={"limit": 2, "after": second["next"]}).json()
    seen += [item["id"] for page in (second, third) for item in page["scans"]]
    assert sorted(seen) == expected
    assert third["next"] is None


@pytest.mark.parametrize("after", ["x", "1_2", "9" * 17 + "_" + "g" * 32, "' OR 1=1 --"])
def test_a_made_up_cursor_is_refused(client: TestClient, db: Session, after: str) -> None:
    sign_in(client, db)
    assert client.get("/scans", params={"after": after}).status_code == 400


def test_filters(client: TestClient, db: Session) -> None:
    user = sign_in(client, db)
    sure = add_scan(db, user, days_old=6)
    unsure = add_scan(db, user, confidence=0.6, days_old=5)
    healthy = add_scan(db, user, label=TumorLabel.NO_TUMOR, days_old=4)
    failed = add_scan(db, user, ScanStatus.FAILED, days_old=3)
    rejected = add_scan(db, user, ScanStatus.REJECTED, days_old=2)
    queued = add_scan(db, user, ScanStatus.QUEUED, days_old=1)
    running = add_scan(db, user, ScanStatus.PROCESSING)
    expected = {
        "?status=active": [running, queued],
        "?status=done": [healthy, unsure, sure],
        "?status=failed": [failed],
        "?status=rejected": [rejected],
        "?result=glioma": [unsure, sure],
        "?result=no_tumor": [healthy],
        "?uncertain=true": [unsure],
        "?result=no_tumor&uncertain=true": [],
    }
    for query, scans in expected.items():
        assert ids(client, query) == [str(scan.id) for scan in scans], query
    assert client.get("/scans?status=anything").status_code == 422
    assert client.get("/scans?limit=101").status_code == 422


def test_only_the_newest_result_of_a_scan_counts(client: TestClient, db: Session) -> None:
    user = sign_in(client, db)
    scan = add_scan(db, user, confidence=0.6)
    old = db.scalars(select(Analysis)).one()
    kind = {"label": "pituitary", "confidence": 0.9, "uncertain": False}
    later = old.created_at + timedelta(minutes=1)
    facts = {**old.facts, "tumor_type": kind}
    db.add(Analysis(scan_id=scan.id, facts=facts, model_name="mock-1", created_at=later))
    db.commit()
    assert ids(client) == [str(scan.id)]
    assert ids(client, "?result=pituitary") == [str(scan.id)]
    assert ids(client, "?result=glioma") == []
    assert ids(client, "?uncertain=true") == []


def test_summary(client: TestClient, db: Session) -> None:
    add_scan(db, add_user(db, "other@example.com"), confidence=0.6)
    user = sign_in(client, db)
    add_scan(db, user, confidence=0.6, days_old=40)
    add_scan(db, user)
    add_scan(db, user, ScanStatus.FAILED)
    add_scan(db, user, ScanStatus.QUEUED)
    since = (utcnow() - timedelta(days=10)).isoformat()
    response = client.get("/scans/summary", params={"since": since})
    assert response.json() == {
        "analysed_since": 1,
        "active": 1,
        "uncertain": 1,
        "to_review": 0,
        "approved": 0,
    }
    assert client.get("/scans/summary").status_code == 422
    assert client.get("/scans/summary?since=2026-12-01T00:00:00").status_code == 422  # no zone


# ---------------------------------------------------------------- deleting one scan


def add_file(db: Session, store: FileStore, scan: Scan, kind: FileKind) -> StoredFile:
    with store.create(db, owner_id=scan.owner_id, scan_id=scan.id, kind=kind) as writer:
        writer.write(b"synthetic")
    assert writer.stored is not None
    return writer.stored


def files_on_disk(store: FileStore) -> list[Path]:
    return [path for path in store.root.rglob("*") if path.is_file()]


def test_delete_removes_everything_made_from_the_scan(
    client: TestClient, db: Session, store: FileStore
) -> None:
    user = sign_in(client, db)
    kept, scan = add_scan(db, user), add_scan(db, user)
    kept_path = store.path_for(add_file(db, store, kept, FileKind.IMAGE).id)
    for kind in (FileKind.IMAGE, FileKind.MASK):
        add_file(db, store, scan, kind)
    report = add_file(db, store, scan, FileKind.REPORT)
    analysis = scan_service.latest_analysis(db, scan)
    assert analysis is not None
    db.add(
        ReportRecord(
            owner_id=user.id,
            analysis_id=analysis.id,
            status=ReportStatus.DONE,
            file_id=report.id,
            finished_at=utcnow(),
        )
    )
    db.commit()
    scan_id = str(scan.id)

    assert client.delete(f"/scans/{scan_id}").status_code == 204
    assert client.get(f"/scans/{scan_id}").status_code == 404
    assert client.delete(f"/scans/{scan_id}").status_code == 404
    assert ids(client) == [str(kept.id)]
    for model, left in ((Scan, 1), (Analysis, 1), (ReportRecord, 0), (StoredFile, 1)):
        assert db.scalar(select(func.count()).select_from(model)) == left
    assert files_on_disk(store) == [kept_path]
    event = audit_events(db)[-1]
    assert (event.event_type, event.actor_user_id) == ("scan.deleted", user.id)
    assert event.details == {"scan_id": scan_id, "files": 3}


def test_another_users_scan_cannot_be_deleted(client: TestClient, db: Session) -> None:
    scan = add_scan(db, add_user(db, "other@example.com"))
    sign_in(client, db)
    response = client.delete(f"/scans/{scan.id}")
    assert (response.status_code, response.json()["detail"]) == (404, SCAN_NOT_FOUND)
    assert db.get(Scan, scan.id) is not None


def test_delete_needs_the_csrf_header(client: TestClient, db: Session) -> None:
    scan = add_scan(db, sign_in(client, db))
    assert client.delete(f"/scans/{scan.id}", headers={"X-CSRF-Token": ""}).status_code == 403


def test_a_file_that_cannot_be_removed_yet_does_not_stop_the_deletion(
    client: TestClient, db: Session, store: FileStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan = add_scan(db, sign_in(client, db))
    add_file(db, store, scan, FileKind.IMAGE)
    db.commit()

    def in_use(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", in_use)
        assert client.delete(f"/scans/{scan.id}").status_code == 204
    assert db.scalar(select(func.count()).select_from(StoredFile)) == 0  # its key is gone


def test_a_scan_deleted_while_it_is_analysed_stays_deleted(
    client: TestClient, db: Session, store: FileStore
) -> None:
    user = sign_in(client, db)
    response = client.post(
        "/scans", content=synthetic.png(), headers={"Content-Type": "application/octet-stream"}
    )
    scan_id = uuid.UUID(response.json()["scan_id"])

    def deleted_meanwhile(*_args: object, **_options: object) -> None:
        scan_service.delete_own_scan(db, store, user=user, scan_id=scan_id)

    process_scan(db, store, scan_id, sandbox=deleted_meanwhile)  # type: ignore[arg-type]
    assert db.scalar(select(func.count()).select_from(Scan)) == 0
    assert files_on_disk(store) == []
    assert audit_events(db)[-1].event_type == "scan.deleted"


def test_deleting_while_a_report_is_asked_for_or_written_never_deadlocks(
    committed: Engine, store: FileStore, redis: RedisContext
) -> None:
    """Real parallel connections, so the locks are real. Every round ends with the scan gone."""
    with Session(committed) as db:
        user_id = add_user(db, f"parallel-{uuid.uuid4().hex}@example.com").id
    problems: list[BaseException] = []

    def ask(scan_id: uuid.UUID) -> None:
        with Session(committed) as db:
            owner = db.get_one(User, user_id)
            try:
                report_service.request_report(
                    db, redis, RateLimiter(redis), user=owner, scan_id=scan_id
                )
                record_id = db.scalar(
                    select(ReportRecord.id)
                    .join(Analysis, Analysis.id == ReportRecord.analysis_id)
                    .where(Analysis.scan_id == scan_id)
                )
                if record_id is not None:
                    process_report(db, store, record_id, writer=MockReportWriter())
            except (report_service.NoResultError, scan_service.ScanNotFoundError):
                pass  # the deletion was first
            except BaseException as exc:
                problems.append(exc)

    def remove(scan_id: uuid.UUID) -> None:
        with Session(committed) as db:
            owner = db.get_one(User, user_id)
            try:
                scan_service.delete_own_scan(db, store, user=owner, scan_id=scan_id)
            except BaseException as exc:
                problems.append(exc)

    for _ in range(10):
        with Session(committed) as db:
            owner = db.get_one(User, user_id)
            scan_id = add_scan(db, owner, label=TumorLabel.NO_TUMOR).id
        threads = [threading.Thread(target=job, args=(scan_id,)) for job in (ask, remove)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        with Session(committed) as db:
            assert db.get(Scan, scan_id) is None
    assert problems == []

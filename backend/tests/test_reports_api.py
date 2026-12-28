"""Asking for a report, the worker job that writes it, and reading it: owner only, encrypted,
limited, audited. Real database and Redis; synthetic data only."""

import json
import re
import uuid
from collections.abc import Sequence
from datetime import timedelta
from functools import cache
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.reports import NO_REPORT, NO_RESULT, NOT_READY, REPORT_UNREADABLE
from app.api.scans import SCAN_NOT_FOUND
from app.core import permissions
from app.core.config import Settings
from app.core.permissions import Action
from app.core.rate_limit import Limit, RedisContext
from app.core.time import utcnow
from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.models import (
    Analysis,
    FileKind,
    InputType,
    ReportRecord,
    ReportStatus,
    Scan,
    ScanStatus,
    StoredFile,
    T2State,
    UploadFormat,
    User,
)
from app.reports.contract import SentenceCheck
from app.reports.interfaces import MaskFile, ReportWriter, WrittenReport
from app.reports.layout import LIMITATION_AI, NOTE_2D, SPECIALIST_LINE
from app.reports.mock import MockReportChecker, MockReportWriter
from app.schemas import reports as schemas
from app.schemas.scans import (
    DISCLAIMER,
    NO_T2_LOCATION_NOTICE,
    ORIENTATION_NOTICE,
    T2_NOTICE,
    UNCERTAIN_NOTICE,
)
from app.services import job_queue
from app.services import reports as report_service
from app.services.storage import FileStore
from app.worker import __main__ as worker_main
from app.worker import sweep
from app.worker.parsing.volume import nifti_gz
from app.worker.report_job import ReportError, process_report
from tests.conftest import ApiFactory
from tests.helpers import PASSWORD, add_user, audit_events
from tests.test_reports import card, cards_with_sides, disagree_card, fault_card, sound_card

MASTER = bytes(range(32))


@cache
def outline(side: Hemisphere | None, shape: tuple[int, int, int] = (240, 240, 155)) -> bytes:
    """A made-up tumor of 24.4 mL in one frontal lobe, on the atlas grid unless told otherwise."""
    voxels = np.zeros(shape, dtype=np.uint8)
    x = 141 if side is Hemisphere.RIGHT else 70
    voxels[x : x + 29, 150:179, 80:109] = 1
    return nifti_gz(voxels, np.eye(4), orientation_known=True)


MASK = outline(Hemisphere.LEFT)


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


@pytest.fixture
def user(client: TestClient, db: Session) -> User:
    return sign_in(client, db)


def finished_scan(
    db: Session,
    store: FileStore,
    user: User,
    facts: FactsCard | None = None,
    *,
    orientation_missing: bool = False,
    mask: bytes | None = None,
) -> Scan:
    facts = facts or sound_card()
    two_d = facts.input_type is InputType.IMAGE_2D
    scan = Scan(
        owner_id=user.id,
        upload_format=UploadFormat.PNG if two_d else UploadFormat.NIFTI_GZ,
        input_type=facts.input_type,
        upload_bytes=1,
        status=ScanStatus.DONE,
        orientation_missing=orientation_missing,
        finished_at=utcnow(),
    )
    db.add(scan)
    db.flush()
    if facts.mask_file is not None:
        with store.create(db, owner_id=user.id, scan_id=scan.id, kind=FileKind.MASK) as writer:
            writer.write(mask or outline(facts.hemisphere))
        assert writer.stored is not None
        facts = facts.model_copy(update={"mask_file": f"masks/{writer.stored.id}.nii.gz"})
    db.add(Analysis(scan_id=scan.id, facts=facts.model_dump(mode="json"), model_name="mock-1"))
    db.commit()
    return scan


def only_report(db: Session) -> ReportRecord:
    db.expire_all()
    return db.scalars(select(ReportRecord)).one()


def jobs(redis: RedisContext) -> list[str]:
    return [str(job) for job in redis.client.lrange(job_queue.report_queue_key(redis), 0, -1)]


def queued(client: TestClient, db: Session, scan: Scan) -> uuid.UUID:
    assert client.post(f"/scans/{scan.id}/report").status_code == 202
    return only_report(db).id


def ask_and_write(client: TestClient, db: Session, store: FileStore, scan: Scan) -> ReportRecord:
    process_report(db, store, queued(client, db, scan), writer=MockReportWriter())
    return only_report(db)


def report_events(db: Session) -> list[tuple[str, dict[str, object]]]:
    return [
        (e.event_type, dict(e.details))
        for e in audit_events(db)
        if e.event_type.startswith("report.")
    ]


# ---------------------------------------------------------------- the whole way


def test_from_request_to_report(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = finished_scan(db, store, user)
    assert client.get(f"/scans/{scan.id}").json()["report"] is None

    response = client.post(f"/scans/{scan.id}/report")
    assert (response.status_code, response.json()) == (202, {"status": "queued"})
    record = only_report(db)
    assert jobs(redis) == [job_queue.encode_report_job(record.id)]
    assert job_queue.decode_report_job(jobs(redis)[0]) == record.id
    waiting = client.get(f"/scans/{scan.id}/report").json()
    assert (waiting["status"], waiting["report"], waiting["checks"]) == ("queued", None, None)
    assert waiting["document"] is None
    assert client.get(f"/scans/{scan.id}").json()["report"] == "queued"

    process_report(db, store, record.id, writer=MockReportWriter())
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["status"] == "done"
    assert list(body["report"]) == [
        "findings",
        "impression",
        "sources",
        "model",
        "background",
        "source_details",
    ]
    assert body["report"]["background"] == [] and body["report"]["source_details"] == []
    assert len(body["checks"]["findings"]) == len(body["report"]["findings"])
    assert len(body["checks"]["impression"]) == len(body["report"]["impression"])
    assert body["writer"] == {"name": "mock-report-1", "mock": True}
    assert body["checker"] == {"name": "cgvm-1", "mock": False}
    assert body["analyzer"] == {"name": "mock-1", "mock": True}
    assert body["disclaimer"] == DISCLAIMER
    assert body["verified_note"] == schemas.VERIFIED_NOTE
    assert list(body["document"]) == [
        "header",
        "examination",
        "technique",
        "indication",
        "findings",
        "impression",
        "limitations",
    ]
    assert body["document"]["indication"] == "Not provided"
    assert body["document"]["limitations"] == [LIMITATION_AI]
    assert body["document"]["impression"][-1] == {
        "text": SPECIALIST_LINE,
        "check": None,
        "place": None,
        "edited": False,
    }
    assert (body["test_fault"], body["error"]) == (None, None)
    assert body["t2_warning"] is None
    assert client.get(f"/scans/{scan.id}").json()["report"] == "done"


def test_the_steps_are_shown_while_it_runs_and_timed_when_done(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:  # D218, D221
    scan = finished_scan(db, store, user)

    def step() -> object:
        body = client.get(f"/scans/{scan.id}/report").json()
        return (body["status"], body["step"])

    seen: list[object] = []

    class Watched(MockReportWriter):
        def write(self, facts: FactsCard) -> WrittenReport:
            seen.append(step())
            return super().write(facts)

    class WatchedChecker(MockReportChecker):
        def check_sentences(self, *args: Any) -> list[SentenceCheck]:
            seen.append(step())
            return super().check_sentences(*args)

    report_id = queued(client, db, scan)
    assert step() == ("queued", None)
    process_report(db, store, report_id, writer=Watched(), checker=WatchedChecker())
    assert (seen[0], set(seen[1:])) == (("processing", "writing"), {("processing", "checking")})
    assert step() == ("done", None)

    record = only_report(db)
    assert record.progress_step is None and record.processing is not None
    assert [s["step"] for s in record.processing["steps"]] == ["writing", "checking"]
    assert record.processing["writer"] == "mock-report-1"
    [finished] = [d for name, d in report_events(db) if name == "report.finished"]
    assert re.fullmatch(
        r"writing report [\d.]+ s, checking claims [\d.]+ s", str(finished["times"])
    )
    # Never on a page of the app.
    assert "processing" not in client.get(f"/scans/{scan.id}/report").json()


def test_the_dates_follow_the_browsers_time_zone(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    ask_and_write(client, db, store, scan)

    def written(query: str) -> str:
        response = client.get(f"/scans/{scan.id}/report{query}")
        assert response.status_code == 200
        field = response.json()["document"]["header"][-1]
        assert field["label"] == "Report date"
        return str(field["value"])

    assert written("?tz=Asia/Karachi").endswith("(UTC+05:00)")
    for query in ("", "?tz=", "?tz=Mars/Base", "?tz=../../etc/passwd", "?tz=C:%5CWindows"):
        assert written(query).endswith("(UTC)")  # labelled, never refused
    assert client.get(f"/scans/{scan.id}/report?tz={'A' * 65}").status_code == 422
    for query in ("", "?tz=Asia/Karachi"):
        pdf = client.get(f"/scans/{scan.id}/report/pdf{query}")
        assert (pdf.status_code, pdf.content[:4]) == (200, b"%PDF")


def test_a_deliberate_mistake_is_marked_in_the_stored_data(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, fault_card())
    record = ask_and_write(client, db, store, scan)
    assert record.test_fault is True
    stored = db.get(StoredFile, record.file_id)
    assert stored is not None
    content = json.loads(store.read_all(stored, max_bytes=10**6))
    assert content["test_fault"] is True

    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["test_fault"] == schemas.TEST_FAULT_NOTICE
    assert body["checks"]["findings"][0]["status"] == "contradicted"
    finished = [details for name, details in report_events(db) if name == "report.finished"]
    assert finished[0]["test_fault"] is True


def test_the_report_is_encrypted_on_disk(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    record = ask_and_write(client, db, store, finished_scan(db, store, user))
    assert record.file_id is not None
    on_disk = store.path_for(record.file_id).read_bytes()
    assert b"hemisphere" not in on_disk
    assert b"findings" not in on_disk


@pytest.mark.parametrize(
    ("facts", "orientation_missing", "warning"),
    [
        (card(input_type=InputType.IMAGE_2D), False, None),  # a note in the findings (D236)
        (card(hemisphere=Hemisphere.CANNOT_VERIFY), True, ORIENTATION_NOTICE),
        (card(label=TumorLabel.NO_TUMOR), True, None),
    ],
    ids=["2d", "no orientation", "no tumor"],
)
def test_the_reason_for_no_location_is_given(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    facts: FactsCard,
    orientation_missing: bool,
    warning: str | None,
) -> None:
    scan = finished_scan(db, store, user, facts, orientation_missing=orientation_missing)
    assert ask_and_write(client, db, store, scan).status is ReportStatus.DONE
    body = client.get(f"/scans/{scan.id}/report").json()
    expected = [LIMITATION_AI] if warning is None else [warning, LIMITATION_AI]
    assert body["document"]["limitations"] == expected
    texts = [sentence["text"] for sentence in body["document"]["findings"]]
    assert (NOTE_2D in texts) is (facts.input_type is InputType.IMAGE_2D)
    statuses = {check["status"] for part in body["checks"].values() for check in part}
    assert "contradicted" not in statuses


@pytest.mark.parametrize(
    ("side", "reason"),
    # A result from before D184 may still name a side: the warning is there, the reason is not.
    [(Hemisphere.CANNOT_VERIFY, NO_T2_LOCATION_NOTICE), (Hemisphere.LEFT, None)],
)
@pytest.mark.parametrize("state", [T2State.EMPTY, T2State.MISSING])
def test_a_study_without_a_usable_t2_is_warned_about(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    state: T2State,
    side: Hemisphere,
    reason: str | None,
) -> None:
    scan = finished_scan(db, store, user, card(hemisphere=side))
    scan.study_t2 = state
    db.commit()
    assert ask_and_write(client, db, store, scan).status is ReportStatus.DONE
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["t2_warning"] == T2_NOTICE
    expected = [T2_NOTICE, *([reason] if reason else []), LIMITATION_AI]
    assert body["document"]["limitations"] == expected


def test_an_uncertain_result_says_so(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, card(confidence=0.6))
    ask_and_write(client, db, store, scan)
    assert client.get(f"/scans/{scan.id}/report").json()["uncertain"] == UNCERTAIN_NOTICE


def test_checks_that_disagree_give_the_headline_and_no_confidence(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, disagree_card())
    analysis = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id)).one()
    analysis.model_details = {"files": [], "presence": {"result": "checks_disagree"}}
    db.commit()
    ask_and_write(client, db, store, scan)
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["status"] == "done"
    assert body["checks_disagree"] == {
        "headline": "Checks disagree: possible abnormal area. Specialist review required.",
        "resembles": "Outline resembles: pituitary",
    }
    assert body["report"]["impression"][0] == "Checks disagree: possible abnormal area."
    assert "98" not in json.dumps(body["report"]) and "%" not in json.dumps(body["report"])
    # The page and the export get the same answer; the confidence is in its facts card only.
    result = client.get(f"/scans/{scan.id}").json()
    assert result["facts"]["tumor_type"]["confidence"] == 0.98
    assert result["checks_disagree"] == body["checks_disagree"]


# ---------------------------------------------------------------- asking


def test_asking_twice_makes_one_report(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = finished_scan(db, store, user)
    report_id = queued(client, db, scan)
    assert client.post(f"/scans/{scan.id}/report").json() == {"status": "queued"}
    process_report(db, store, report_id, writer=MockReportWriter())
    assert client.post(f"/scans/{scan.id}/report").json() == {"status": "done"}
    assert len(jobs(redis)) == 1


def test_no_report_without_a_result(client: TestClient, db: Session, user: User) -> None:
    scan = Scan(owner_id=user.id, upload_format=UploadFormat.PNG, upload_bytes=1)
    db.add(scan)
    db.commit()
    response = client.post(f"/scans/{scan.id}/report")
    assert (response.status_code, response.json()["detail"]) == (409, NO_RESULT)
    response = client.get(f"/scans/{scan.id}/report")
    assert (response.status_code, response.json()["detail"]) == (404, NO_REPORT)


def test_a_rejected_scan_gets_no_report(client: TestClient, db: Session, user: User) -> None:
    """It has a facts card (D55), but no result."""
    scan = Scan(
        owner_id=user.id,
        upload_format=UploadFormat.PNG,
        upload_bytes=1,
        status=ScanStatus.REJECTED,
        error_code="not_brain_mri",
        finished_at=utcnow(),
    )
    db.add(scan)
    db.flush()
    db.add(Analysis(scan_id=scan.id, facts={"is_brain_mri": False}, model_name="mock-1"))
    db.commit()
    assert client.post(f"/scans/{scan.id}/report").status_code == 409


def test_another_users_report_looks_missing(
    client: TestClient, make_api: ApiFactory, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    ask_and_write(client, db, store, scan)
    other = make_api(storage_dir=store.root)
    sign_in(other, db, "other@example.com")
    for method in ("GET", "POST"):
        theirs = other.request(method, f"/scans/{scan.id}/report")
        missing = other.request(method, f"/scans/{uuid.uuid4()}/report")
        assert theirs.status_code == missing.status_code == 404
        assert theirs.json() == missing.json() == {"detail": SCAN_NOT_FOUND}


def test_sign_in_and_csrf_are_required(make_api: ApiFactory, client: TestClient) -> None:
    path = f"/scans/{uuid.uuid4()}/report"
    assert client.get(path).status_code == 401
    assert client.post(path).status_code == 401
    assert make_api(csrf=False).post(path).status_code == 403


@pytest.mark.parametrize(
    ("method", "action"), [("POST", Action.CREATE_REPORT), ("GET", Action.VIEW_REPORT)]
)
def test_the_permission_module_decides(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    action: Action,
) -> None:
    scan = finished_scan(db, store, user)
    monkeypatch.setitem(permissions._RULES, action, frozenset())
    assert client.request(method, f"/scans/{scan.id}/report").status_code == 403


def test_reports_are_limited_per_account(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(report_service, "REPORTS_PER_USER", Limit("report-user", 1, 3600))
    scan = finished_scan(db, store, user)
    assert client.post(f"/scans/{scan.id}/report").status_code == 202
    response = client.post(f"/scans/{scan.id}/report")
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0


# ---------------------------------------------------------------- reading


def test_views_are_audited_but_polling_is_not(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    report_id = queued(client, db, scan)
    client.get(f"/scans/{scan.id}/report")
    process_report(db, store, report_id, writer=MockReportWriter())
    client.get(f"/scans/{scan.id}/report")
    assert [name for name, _ in report_events(db)] == [
        "report.requested",
        "report.finished",
        "report.viewed",
    ]


def test_a_damaged_report_is_an_error_not_a_report(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    record = ask_and_write(client, db, store, scan)
    assert record.file_id is not None
    path = store.path_for(record.file_id)
    content = bytearray(path.read_bytes())
    content[-1] ^= 1
    path.write_bytes(bytes(content))
    response = client.get(f"/scans/{scan.id}/report")
    assert (response.status_code, response.json()) == (500, {"detail": REPORT_UNREADABLE})


# ---------------------------------------------------------------- the PDF


def test_the_pdf_of_a_finished_report(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, fault_card())
    ask_and_write(client, db, store, scan)
    files = sorted(store.root.rglob("*"))
    response = client.get(f"/scans/{scan.id}/report/pdf")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == (
        f'attachment; filename="neuroscanai-report-{scan.id.hex[:8]}.pdf"'
    )
    assert response.headers["cache-control"] == "no-store"
    text = " ".join(
        " ".join(page.extract_text().split()) for page in PdfReader(BytesIO(response.content)).pages
    )
    assert DISCLAIMER in text
    assert "contradicted by the tumor outline" in text
    assert str(scan.id) in text
    assert user.email not in text
    assert sorted(store.root.rglob("*")) == files  # nothing is stored
    assert report_events(db)[-1][0] == "report.downloaded"


def test_no_pdf_before_the_report_is_finished(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    path = f"/scans/{scan.id}/report/pdf"
    response = client.get(path)
    assert (response.status_code, response.json()["detail"]) == (404, NO_REPORT)
    report_id = queued(client, db, scan)
    response = client.get(path)
    assert (response.status_code, response.json()["detail"]) == (409, NOT_READY)
    process_report(db, store, report_id, writer=CrashingWriter())
    assert client.get(path).status_code == 409
    assert "report.downloaded" not in [name for name, _ in report_events(db)]


def test_the_pdf_is_for_the_owner_only(
    client: TestClient,
    make_api: ApiFactory,
    db: Session,
    store: FileStore,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scan = finished_scan(db, store, user)
    ask_and_write(client, db, store, scan)
    path = f"/scans/{scan.id}/report/pdf"
    other = make_api(storage_dir=store.root)
    assert other.get(path).status_code == 401
    sign_in(other, db, "other@example.com")
    theirs, missing = other.get(path), other.get(f"/scans/{uuid.uuid4()}/report/pdf")
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json() == {"detail": SCAN_NOT_FOUND}
    monkeypatch.setitem(permissions._RULES, Action.DOWNLOAD_REPORT, frozenset())
    assert client.get(path).status_code == 403


def test_pdfs_are_limited_per_account(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(report_service, "PDFS_PER_USER", Limit("report-pdf-user", 1, 3600))
    scan = finished_scan(db, store, user)
    ask_and_write(client, db, store, scan)
    assert client.get(f"/scans/{scan.id}/report/pdf").status_code == 200
    assert client.get(f"/scans/{scan.id}/report/pdf").status_code == 429


def test_a_damaged_report_gives_no_pdf(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    record = ask_and_write(client, db, store, scan)
    assert record.file_id is not None
    path = store.path_for(record.file_id)
    path.write_bytes(path.read_bytes()[:-1])
    response = client.get(f"/scans/{scan.id}/report/pdf")
    assert (response.status_code, response.json()) == (500, {"detail": REPORT_UNREADABLE})


# ---------------------------------------------------------------- the job


class RecordingChecker(MockReportChecker):
    def __init__(self) -> None:
        self.masks: list[MaskFile | None] = []

    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        self.masks.append(mask)
        return super().check_sentences(sentences, facts, mask)


def test_the_checker_gets_the_mask_path_and_can_read_the_mask(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    """What the real check (CGVM) needs in Phase 3, without a change to the interface."""
    checker = RecordingChecker()
    report_id = queued(client, db, finished_scan(db, store, user, mask=MASK))
    process_report(db, store, report_id, writer=MockReportWriter(), checker=checker)
    (mask,) = checker.masks
    assert mask is not None
    assert mask.path.is_file()
    assert mask.path.read_bytes() != MASK  # encrypted on disk
    assert mask.read() == MASK


def finding_statuses(client: TestClient, scan: Scan) -> dict[str, str]:
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["status"] == "done"
    pairs = zip(body["report"]["findings"], body["checks"]["findings"], strict=True)
    return {sentence: check["status"] for sentence, check in pairs}


@pytest.mark.parametrize("side", [Hemisphere.LEFT, Hemisphere.RIGHT])
def test_a_new_report_is_checked_against_the_stored_outline(
    client: TestClient, db: Session, store: FileStore, user: User, side: Hemisphere
) -> None:
    sound = (c for c in cards_with_sides() if not MockReportWriter().write(c).test_fault)
    facts = next(c for c in sound if c.hemisphere is side)
    scan = finished_scan(db, store, user, facts)
    ask_and_write(client, db, store, scan)
    found = finding_statuses(client, scan)
    assert found[f"A tumor is outlined in the {side.value} hemisphere."] == "verified"
    assert found["It involves the frontal lobe."] == "verified"
    assert found["The tumor core volume is 24.1 ml."] == "verified"


def test_the_stored_outline_decides_not_the_facts_card(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(
        db, store, user, card(hemisphere=Hemisphere.LEFT), mask=outline(Hemisphere.RIGHT)
    )
    ask_and_write(client, db, store, scan)
    assert client.get(f"/scans/{scan.id}/report").json()["contradicted"] is not None


def test_off_the_atlas_grid_and_without_a_t2_the_volume_is_still_checked(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    other_grid = outline(Hemisphere.LEFT, (200, 200, 120))
    for mask, t2 in ((other_grid, None), (None, T2State.MISSING)):
        scan = finished_scan(db, store, user, mask=mask)  # a card that names a side
        scan.study_t2 = t2
        db.commit()
        client.post(f"/scans/{scan.id}/report")
        record = db.scalars(
            select(ReportRecord).where(ReportRecord.status == ReportStatus.QUEUED)
        ).one()
        process_report(db, store, record.id, writer=MockReportWriter())
        found = finding_statuses(client, scan)
        assert found["The tumor core volume is 24.1 ml."] == "verified"
        assert found["It involves the frontal lobe."] == "cannot_verify"


@pytest.mark.parametrize("facts", [card(input_type=InputType.IMAGE_2D), disagree_card()])
def test_a_2d_report_is_finished_without_opening_its_outline(
    client: TestClient, db: Session, store: FileStore, user: User, facts: FactsCard
) -> None:
    scan = finished_scan(db, store, user, facts, mask=b"never opened")
    ask_and_write(client, db, store, scan)
    assert set(finding_statuses(client, scan).values()) == {"no_location_claim"}


def test_a_damaged_outline_still_gives_a_report(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, mask=b"not a nifti file")
    ask_and_write(client, db, store, scan)
    assert finding_statuses(client, scan)["The tumor core volume is 24.1 ml."] == "cannot_verify"


def test_no_mask_without_a_tumor(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    checker = RecordingChecker()
    scan = finished_scan(db, store, user, card(label=TumorLabel.NO_TUMOR))
    process_report(db, store, queued(client, db, scan), checker=checker, writer=MockReportWriter())
    assert checker.masks == [None]


class CrashingWriter(ReportWriter):
    name = "crash"

    def write(self, facts: FactsCard) -> WrittenReport:
        raise RuntimeError("the secret sentence")


class WrongNameWriter(MockReportWriter):
    def write(self, facts: FactsCard) -> WrittenReport:
        written = super().write(facts)
        return WrittenReport(written.report.model_copy(update={"model": "someone-else"}))


@pytest.mark.parametrize(
    ("writer", "code"),
    [
        (CrashingWriter(), ReportError.WRITING_FAILED),
        (WrongNameWriter(), ReportError.INVALID_REPORT),
    ],
)
def test_a_failed_report_keeps_nothing_and_can_be_asked_for_again(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    caplog: pytest.LogCaptureFixture,
    writer: ReportWriter,
    code: ReportError,
) -> None:
    scan = finished_scan(db, store, user)
    process_report(db, store, queued(client, db, scan), writer=writer)
    record = only_report(db)
    assert (record.status, record.error_code) == (ReportStatus.FAILED, code)
    assert db.scalars(select(StoredFile).where(StoredFile.kind == FileKind.REPORT)).all() == []
    assert "secret sentence" not in caplog.text
    body = client.get(f"/scans/{scan.id}/report").json()
    assert (body["status"], body["error"]) == ("failed", schemas.ERROR_MESSAGES[code])

    assert ask_and_write(client, db, store, scan).status is ReportStatus.DONE


def test_a_missing_mask_fails_the_report(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user)
    store.delete(db, db.scalars(select(StoredFile).where(StoredFile.kind == FileKind.MASK)).one())
    db.commit()
    process_report(db, store, queued(client, db, scan), writer=MockReportWriter())
    assert only_report(db).error_code == ReportError.INVALID_REPORT


def test_a_report_is_written_only_once(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    record = ask_and_write(client, db, store, finished_scan(db, store, user))
    file_id = record.file_id
    process_report(db, store, record.id, writer=MockReportWriter())  # a duplicate job
    assert only_report(db).file_id == file_id
    gone = uuid.uuid4()  # a job for a report that is gone
    process_report(db, store, gone, writer=MockReportWriter())


class GivingUpWriter(MockReportWriter):
    """The sweep gives up on the report while it is being written."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def write(self, facts: FactsCard) -> WrittenReport:
        record = only_report(self._db)
        record.status = ReportStatus.FAILED
        record.error_code = ReportError.INTERRUPTED.value
        record.finished_at = utcnow()
        self._db.commit()
        return super().write(facts)


def test_a_late_report_is_dropped(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    report_id = queued(client, db, finished_scan(db, store, user))
    process_report(db, store, report_id, writer=GivingUpWriter(db))
    assert only_report(db).error_code == ReportError.INTERRUPTED
    assert db.scalars(select(StoredFile).where(StoredFile.kind == FileKind.REPORT)).all() == []


def test_the_sweep_handles_lost_and_interrupted_reports(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    report_id = queued(client, db, finished_scan(db, store, user))
    redis.client.delete(job_queue.report_queue_key(redis))
    assert sweep.sweep(db, store, redis).reports_requeued == 0  # too recent to count as lost
    record = only_report(db)
    record.updated_at = utcnow() - timedelta(minutes=3)
    db.commit()
    assert sweep.sweep(db, store, redis).reports_requeued == 1
    assert sweep.sweep(db, store, redis).reports_requeued == 0
    assert jobs(redis) == [job_queue.encode_report_job(report_id)]

    record = only_report(db)
    record.status = ReportStatus.PROCESSING
    record.updated_at = utcnow() - timedelta(minutes=11)
    db.commit()
    assert sweep.sweep(db, store, redis).reports_interrupted == 1
    assert only_report(db).error_code == ReportError.INTERRUPTED


def test_every_report_error_has_a_text() -> None:
    assert set(schemas.ERROR_MESSAGES) == set(ReportError)


def test_the_worker_tells_the_two_queues_apart(
    client: TestClient,
    db: Session,
    store: FileStore,
    redis: RedisContext,
    settings: Settings,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scans: list[uuid.UUID] = []
    monkeypatch.setattr(
        worker_main, "process_scan", lambda _db, _store, id_, **_: scans.append(id_)
    )
    report_id, scan_id = queued(client, db, finished_scan(db, store, user)), uuid.uuid4()
    scan_queue, report_queue = job_queue.queue_key(redis), job_queue.report_queue_key(redis)

    def run(queue: str, raw: str) -> None:
        worker_main.run_job(
            db, store, redis, settings, queue=queue, raw=raw, writer=MockReportWriter()
        )

    run(scan_queue, job_queue.encode_job(scan_id))
    run(scan_queue, job_queue.encode_report_job(report_id))  # wrong queue: dropped
    run(report_queue, "not json")
    assert scans == [scan_id]
    assert only_report(db).status is ReportStatus.QUEUED
    run(report_queue, job_queue.encode_report_job(report_id))
    assert only_report(db).status is ReportStatus.DONE


# ---------------------------------------------------------------- the database


def test_the_database_keeps_one_report_per_result(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    queued(client, db, finished_scan(db, store, user))
    first = only_report(db)
    db.add(ReportRecord(owner_id=user.id, analysis_id=first.analysis_id))
    with pytest.raises(IntegrityError, match="uq_reports_analysis_id"):
        db.flush()


def test_deleting_the_user_deletes_the_report_and_its_key(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    ask_and_write(client, db, store, finished_scan(db, store, user))
    db.delete(user)
    db.commit()
    assert db.scalars(select(ReportRecord)).all() == []
    assert db.scalars(select(StoredFile)).all() == []

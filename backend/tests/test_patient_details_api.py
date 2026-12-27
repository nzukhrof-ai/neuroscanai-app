"""Patient details (D207 to D210): the owner's only, encrypted at rest, audited without values, in
the report header, the History list and the export, and gone with the scan. Made-up names only."""

import io
import json
import logging
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.scans import SCAN_NOT_FOUND
from app.core.config import Settings
from app.core.crypto import DecryptionError
from app.core.rate_limit import Limit
from app.core.time import utcnow
from app.inference.contract import FactsCard
from app.models import InputType, PatientDetailsRecord, Scan, ScanStatus, User, UserRole
from app.schemas.patient_details import FIELD_ERRORS, NOT_VALID, PatientDetails
from app.services import patient_details as service
from app.services.patient_details import PatientVault
from app.services.storage import FileStore
from tests.conftest import ApiFactory
from tests.helpers import PASSWORD, audit_events, turn_on_2fa
from tests.test_reports import card
from tests.test_reports_api import MASTER, ask_and_write, finished_scan, sign_in

DETAILS: dict[str, Any] = {
    "name": "Test Patient 001",
    "patient_id": "TEST-0001",
    "age": 45,
    "sex": "female",
    "referring_doctor": "Dr. Example Übung",
    "indication": "Made-up headache for three weeks.",
    "exam_date": "2026-12-20",
}
VALUES = [str(DETAILS[key]) for key in DETAILS if key not in ("age", "sex")]
EMPTY = dict.fromkeys(DETAILS)


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


@pytest.fixture
def user(client: TestClient, db: Session) -> User:
    return sign_in(client, db)


@pytest.fixture
def scan(db: Session, store: FileStore, user: User) -> Scan:
    return finished_scan(db, store, user)


def url(scan: Scan | uuid.UUID) -> str:
    return f"/scans/{scan.id if isinstance(scan, Scan) else scan}/patient-details"


def save(client: TestClient, scan: Scan, **changes: object) -> None:
    assert client.put(url(scan), json=DETAILS | changes).status_code == 200


def records(db: Session) -> list[PatientDetailsRecord]:
    db.expire_all()
    return list(db.scalars(select(PatientDetailsRecord)))


def patient_events(db: Session) -> list[tuple[str, dict[str, object]]]:
    return [
        (e.event_type.removeprefix("patient.details_"), dict(e.details))
        for e in audit_events(db)
        if e.event_type.startswith("patient.")
    ]


# ---------------------------------------------------------------- saving and reading


def test_save_read_change_and_delete(
    client: TestClient, db: Session, user: User, scan: Scan
) -> None:
    assert client.get(url(scan)).json() == EMPTY
    answer = client.put(url(scan), json=DETAILS)
    assert (answer.status_code, answer.json()) == (200, DETAILS)
    assert client.get(url(scan)).json() == DETAILS
    save(client, scan, age=46, referring_doctor=None)
    save(client, scan, age=46, referring_doctor=None)  # the same again is not a change
    assert client.get(url(scan)).json() == DETAILS | {"age": 46, "referring_doctor": None}
    assert client.delete(url(scan)).status_code == 204
    assert client.delete(url(scan)).status_code == 204
    assert client.get(url(scan)).json() == EMPTY
    assert records(db) == []

    ref = {"scan_id": str(scan.id)}
    everything = "name, patient_id, age, sex, referring_doctor, indication, exam_date"
    assert patient_events(db) == [
        ("added", ref | {"fields": everything}),
        ("viewed", ref | {"shown_in": "form"}),
        ("changed", ref | {"fields": "age, referring_doctor"}),
        ("viewed", ref | {"shown_in": "form"}),
        ("deleted", ref),
    ]
    assert all(e.actor_user_id == user.id for e in audit_events(db))


def test_the_audit_log_never_holds_a_value(client: TestClient, db: Session, scan: Scan) -> None:
    save(client, scan)
    save(client, scan, name="Test Patient 002")
    client.get(url(scan))
    client.get("/scans?patient_ids=true")
    client.delete(f"/scans/{scan.id}")
    log = json.dumps([[e.event_type, e.details] for e in audit_events(db)])
    assert not any(value in log for value in [*VALUES, "Test Patient 002"])


def test_every_field_is_optional_and_empty_ones_leave_nothing(
    client: TestClient, db: Session, scan: Scan
) -> None:
    assert client.put(url(scan), json={}).status_code == 200
    assert client.put(url(scan), json={"name": "  ", "indication": "\n"}).json() == EMPTY
    assert records(db) == [] and patient_events(db) == []
    assert client.put(url(scan), json={"age": 0}).json() == EMPTY | {"age": 0}
    assert client.put(url(scan), json={}).json() == EMPTY
    assert records(db) == []
    assert [name for name, _ in patient_events(db)] == ["added", "deleted"]


def test_text_becomes_one_tidy_line(client: TestClient, scan: Scan) -> None:
    body = {"name": "  Test \t Patient ", "indication": "One line,\r\nanother.", "sex": None}
    saved = client.put(url(scan), json=body | {"referring_doctor": "Dr. Ade\u0301"}).json()
    assert saved["name"] == "Test Patient"
    assert saved["indication"] == "One line, another."
    assert saved["referring_doctor"] == "Dr. Ad\u00e9"


@pytest.mark.parametrize("state", [ScanStatus.QUEUED, ScanStatus.PROCESSING])
def test_they_can_be_saved_while_the_scan_waits(
    client: TestClient, db: Session, scan: Scan, state: ScanStatus
) -> None:
    scan.status, scan.finished_at = state, None
    db.commit()
    save(client, scan)


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "Zz" * 61),
        ("name", "\u0641\u0627\u0637\u0645\u06c1"),  # Urdu: the PDF could not print it (D210)
        ("name", "Zebra\u0000Zz"),
        ("name", "Zebra\u202eZz"),
        ("patient_id", "Z" * 65),
        ("indication", "Zebra " * 100),
        ("age", 131),
        ("age", -7131),
        ("age", "Zebra"),
        ("age", True),
        ("sex", "Zebra"),
        ("exam_date", "Zebra"),
        ("exam_date", (utcnow() + timedelta(days=3)).date().isoformat()),
        ("exam_date", "1899-12-31"),
    ],
)
def test_a_refused_value_is_named_by_field_and_never_repeated(
    client: TestClient,
    db: Session,
    scan: Scan,
    caplog: pytest.LogCaptureFixture,
    field: str,
    value: object,
) -> None:
    caplog.set_level(logging.DEBUG)
    answer = client.put(url(scan), json={field: value})
    assert answer.status_code == 422
    assert answer.json() == {"detail": [{"loc": ["body", field], "msg": FIELD_ERRORS[field]}]}
    assert str(value) not in answer.text and "Zebra" not in caplog.text
    assert records(db) == []


@pytest.mark.parametrize(
    "body", [b'{"name": "Zebra', b'["Zebra"]', b'{"Zebra": 1}', b'"Zebra"', b""]
)
def test_a_broken_body_is_refused_without_repeating_it(
    client: TestClient, scan: Scan, body: bytes
) -> None:
    headers = {"Content-Type": "application/json"}
    answer = client.put(url(scan), content=body, headers=headers)
    assert (answer.status_code, answer.json()) == (422, {"detail": NOT_VALID})


def test_another_users_scan_is_not_found(
    client: TestClient, make_api: ApiFactory, db: Session, store: FileStore, scan: Scan
) -> None:
    save(client, scan)
    other = make_api(storage_dir=store.root)
    sign_in(other, db, "other@example.com")
    for answer in (
        other.get(url(scan)),
        other.put(url(scan), json=DETAILS),
        other.delete(url(scan)),
        other.get(url(uuid.uuid4())),
    ):
        assert (answer.status_code, answer.json()) == (404, {"detail": SCAN_NOT_FOUND})
    assert "TEST-0001" not in other.get("/scans?patient_ids=true").text
    assert other.get("/scans/dashboard").json() == {"recent": [], "latest_3d": None}
    assert len(records(db)) == 1


def test_signing_in_is_required(make_api: ApiFactory, scan: Scan) -> None:
    stranger = make_api()
    assert stranger.get(url(scan)).status_code == 401
    assert stranger.put(url(scan), json=DETAILS).status_code == 401
    assert stranger.delete(url(scan)).status_code == 401


def test_changes_are_limited(
    client: TestClient, scan: Scan, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "CHANGES_PER_USER", Limit("patient-details-user", 2, 3600))
    save(client, scan)
    assert client.delete(url(scan)).status_code == 204
    assert client.put(url(scan), json=DETAILS).status_code == 429


# ---------------------------------------------------------------- at rest


def test_nothing_is_readable_in_the_database(client: TestClient, db: Session, scan: Scan) -> None:
    save(client, scan)
    (first,) = records(db)
    old = (first.wrapped_key, first.sealed)
    row = db.execute(text("SELECT * FROM patient_details")).mappings().one()
    stored = b"|".join(bytes(v) if isinstance(v, bytes) else str(v).encode() for v in row.values())
    for value in [*VALUES, "female", "name", "patient_id"]:
        assert value.encode() not in stored
    save(client, scan, age=46)
    (now,) = records(db)
    assert now.wrapped_key != old[0] and now.sealed != old[1]  # a new key for every value


def test_a_value_moved_to_another_scan_or_changed_does_not_open(
    client: TestClient, db: Session, scan: Scan
) -> None:
    vault = PatientVault(MASTER)
    wrapped, sealed = vault.seal(scan.id, PatientDetails(name="Test Patient 001"))

    def record(scan_id: uuid.UUID, sealed: bytes) -> PatientDetailsRecord:
        return PatientDetailsRecord(scan_id=scan_id, wrapped_key=wrapped, sealed=sealed)

    assert vault.open(record(scan.id, sealed)).name == "Test Patient 001"
    for damaged in (
        record(uuid.uuid4(), sealed),
        record(scan.id, sealed[:-1] + bytes([sealed[-1] ^ 1])),
    ):
        with pytest.raises(DecryptionError):
            vault.open(damaged)
    with pytest.raises(DecryptionError):
        PatientVault(bytes(32)).open(record(scan.id, sealed))


def damage(db: Session) -> None:
    (stored,) = records(db)
    stored.sealed = stored.sealed[:-1] + bytes([stored.sealed[-1] ^ 1])
    db.commit()


def test_damaged_details_do_not_hide_the_report_and_can_be_entered_again(
    client: TestClient, db: Session, store: FileStore, scan: Scan
) -> None:
    ask_and_write(client, db, store, scan)
    save(client, scan)
    damage(db)
    assert client.get(url(scan)).status_code == 500
    document = client.get(f"/scans/{scan.id}/report").json()["document"]
    assert document["header"][0] == {
        "label": "Patient name",
        "value": "Could not be read",
        "missing": False,
    }
    assert document["indication"] == "Could not be read"
    assert client.get("/scans?patient_ids=true").json()["scans"][0]["patient_id"] is None
    save(client, scan)
    assert client.get(url(scan)).json() == DETAILS


# ---------------------------------------------------------------- where they are shown


def test_they_are_in_the_header_of_the_report_and_the_pdf_only_when_shown(
    client: TestClient, db: Session, store: FileStore, scan: Scan
) -> None:
    ask_and_write(client, db, store, scan)
    before = client.get(f"/scans/{scan.id}/report").json()
    assert patient_events(db) == []  # nothing to view yet
    save(client, scan)  # after the report was written: it is not written again
    body = client.get(f"/scans/{scan.id}/report?tz=Asia/Karachi").json()
    header = {field["label"]: field["value"] for field in body["document"]["header"]}
    assert header.pop("Report date").endswith("(UTC+05:00)")
    assert header == {
        "Patient name": "Test Patient 001",
        "Patient ID": "TEST-0001",
        "Age": "45 years",
        "Sex": "Female",
        "Referring doctor": "Dr. Example Übung",
        "Exam date": "20 December 2026",
    }
    assert body["document"]["indication"] == DETAILS["indication"]
    assert body["report"] == before["report"] and body["checks"] == before["checks"]

    pdf = client.get(f"/scans/{scan.id}/report/pdf")
    reader = PdfReader(io.BytesIO(pdf.content))
    printed = " ".join(" ".join(page.extract_text().split()) for page in reader.pages)
    for value in [*header.values(), DETAILS["indication"]]:
        assert value in printed
    named = f"{pdf.headers['content-disposition']} {reader.metadata}"
    assert "Patient 001" not in named and "TEST-0001" not in named

    ref = {"scan_id": str(scan.id)}
    assert patient_events(db)[1:] == [
        ("viewed", ref | {"shown_in": "report"}),
        ("viewed", ref | {"shown_in": "pdf"}),
    ]


@pytest.mark.parametrize(("age", "shown"), [(0, "Under 1 year"), (1, "1 year"), (2, "2 years")])
def test_the_age_in_words(
    client: TestClient, db: Session, store: FileStore, scan: Scan, age: int, shown: str
) -> None:
    ask_and_write(client, db, store, scan)
    client.put(url(scan), json={"age": age})
    header = client.get(f"/scans/{scan.id}/report").json()["document"]["header"]
    assert header[2] == {"label": "Age", "value": shown, "missing": False}


def test_history_gets_the_patient_id_only_when_it_asks(
    client: TestClient, db: Session, store: FileStore, user: User, scan: Scan
) -> None:  # D208
    finished_scan(db, store, user)  # one without details
    save(client, scan)
    plain = client.get("/scans")
    assert "TEST-0001" not in plain.text and "Test Patient" not in plain.text
    assert len(patient_events(db)) == 1  # added
    asked = client.get("/scans?patient_ids=true")
    found = {item["id"]: item["patient_id"] for item in asked.json()["scans"]}
    assert found[str(scan.id)] == "TEST-0001" and list(found.values()).count(None) == 1
    assert "Test Patient" not in asked.text  # never the name
    assert patient_events(db)[1:] == [("viewed", {"shown_in": "history", "scans": 1})]
    assert "TEST-0001" not in client.get(f"/scans/{scan.id}").text  # nor on the result page


def dashboard(client: TestClient) -> dict[str, Any]:
    answer = client.get("/scans/dashboard")
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


SHOWN = {"name": "Test Patient 001", "patient_id": "TEST-0001", "unreadable": False}
NOTHING = {"name": None, "patient_id": None, "unreadable": False}


def test_the_dashboard_shows_name_and_id_to_the_owner_with_one_audit_entry(
    client: TestClient, db: Session, store: FileStore, user: User, scan: Scan
) -> None:  # D231, which replaces D208 for the dashboard
    without = finished_scan(db, store, user)
    save(client, scan)
    body = dashboard(client)
    assert {row["scan"]["id"]: row["patient"] for row in body["recent"]} == {
        str(scan.id): SHOWN,
        str(without.id): NOTHING,
    }
    # Name and ID only: the rest stays in the report and the form.
    others = [v for v in VALUES if v not in ("Test Patient 001", "TEST-0001")]
    assert not any(value in json.dumps(body, ensure_ascii=False) for value in others)
    assert patient_events(db)[1:] == [("viewed", {"shown_in": "dashboard", "scans": 1})]
    assert audit_events(db)[-1].actor_user_id == user.id
    log = json.dumps([[e.event_type, e.details] for e in audit_events(db)])
    assert not any(value in log for value in VALUES)


def test_the_referring_doctor_is_there_for_the_latest_3d_scan_only(
    client: TestClient, db: Session, store: FileStore, user: User, scan: Scan
) -> None:  # D232
    doctor = str(DETAILS["referring_doctor"])
    client.put(url(scan), json={"referring_doctor": doctor})
    body = dashboard(client)
    assert body["latest_3d"]["patient"] == NOTHING | {"referring_doctor": doctor}
    assert body["recent"][0]["patient"] == NOTHING
    # Shown, so audited, also without a name or an ID.
    assert patient_events(db)[1:] == [("viewed", {"shown_in": "dashboard", "scans": 1})]

    newer = finished_scan(db, store, user)
    body = dashboard(client)
    assert body["latest_3d"]["scan"]["id"] == str(newer.id)
    assert body["latest_3d"]["patient"] == NOTHING | {"referring_doctor": None}
    assert doctor not in json.dumps(body, ensure_ascii=False)
    assert len(patient_events(db)) == 2  # nothing shown, nothing written

    client.put(url(scan), json={})  # empty: deleted
    save(client, newer)
    damage(db)
    damaged = dashboard(client)["latest_3d"]["patient"]
    assert damaged == NOTHING | {"unreadable": True, "referring_doctor": None}


def test_a_dashboard_without_name_and_id_is_not_audited(
    client: TestClient, db: Session, scan: Scan
) -> None:
    client.put(url(scan), json={"age": 45})
    assert dashboard(client)["recent"][0]["patient"] == NOTHING
    assert [name for name, _ in patient_events(db)] == ["added"]


@pytest.mark.parametrize("role", [UserRole.CLINICIAN, UserRole.ADMIN])
def test_the_dashboard_never_shows_them_to_another_user_or_an_admin(
    client: TestClient,
    make_api: ApiFactory,
    db: Session,
    settings: Settings,
    store: FileStore,
    scan: Scan,
    role: UserRole,
) -> None:
    save(client, scan)
    other = make_api(storage_dir=store.root)
    account = sign_in(other, db, "other@example.com")
    if role is UserRole.ADMIN:
        turn_on_2fa(db, settings, account)
        account.role = role
        db.commit()
    own = finished_scan(db, store, account)
    body = dashboard(other)
    assert [row["scan"]["id"] for row in body["recent"]] == [str(own.id)]
    assert body["recent"][0]["patient"] == NOTHING
    assert str(scan.id) not in json.dumps(body)
    assert not any(value in json.dumps(body, ensure_ascii=False) for value in VALUES)
    assert [name for name, _ in patient_events(db)] == ["added"]


def test_a_damaged_entry_says_so_and_the_rest_of_the_dashboard_stays(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    scan: Scan,
    caplog: pytest.LogCaptureFixture,
) -> None:
    save(client, scan)
    damage(db)
    fine = finished_scan(db, store, user)
    save(client, fine)
    patients = {row["scan"]["id"]: row["patient"] for row in dashboard(client)["recent"]}
    assert patients[str(scan.id)] == NOTHING | {"unreadable": True}
    assert patients[str(fine.id)] == SHOWN
    assert patient_events(db)[-1] == ("viewed", {"shown_in": "dashboard", "scans": 1})
    assert str(scan.id) in caplog.text and not any(value in caplog.text for value in VALUES)


def test_the_latest_3d_scan_is_there_when_it_is_older_than_the_newest_five(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    assert dashboard(client) == {"recent": [], "latest_3d": None}
    now = utcnow()

    def add(facts: FactsCard, days: int) -> Scan:
        made = finished_scan(db, store, user, facts)
        made.created_at = now - timedelta(days=days)
        db.commit()
        return made

    flat = [add(card(input_type=InputType.IMAGE_2D), day) for day in range(5)]
    assert dashboard(client)["latest_3d"] is None
    add(card(), 9)
    study = add(card(), 8)
    failed = add(card(), 6)  # newer, but not finished
    failed.status, failed.error_code = ScanStatus.FAILED, "unreadable"
    db.commit()
    save(client, study)
    save(client, flat[0])
    body = dashboard(client)
    assert [row["scan"]["id"] for row in body["recent"]] == [str(s.id) for s in flat]
    latest = body["latest_3d"]
    assert latest["patient"] == SHOWN | {"referring_doctor": DETAILS["referring_doctor"]}
    assert latest["scan"] == client.get(f"/scans/{study.id}").json()
    assert patient_events(db)[-1] == ("viewed", {"shown_in": "dashboard", "scans": 2})


# ---------------------------------------------------------------- export and deletion


def test_the_export_includes_them_labelled(
    client: TestClient, db: Session, store: FileStore, scan: Scan
) -> None:
    ask_and_write(client, db, store, scan)
    save(client, scan)
    answer = client.post("/auth/me/export", json={"password": PASSWORD})
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    folder = f"scans/{scan.created_at:%Y-%m-%d}_{scan.id}/"
    exported = json.loads(archive.read(folder + "patient_details.json"))
    assert "identify a person" in exported.pop("note")
    assert exported == DETAILS
    assert "patient_details.json" in json.loads(archive.read(folder + "result.json"))["files"]
    assert "Test Patient 001" in archive.read(folder + "report.json").decode()
    assert "patient_details.json" in archive.read("README.txt").decode()
    # The model's draft and the result never have them.
    assert b"Test Patient 001" not in archive.read(folder + "result.json")
    assert ("viewed", {"scan_id": str(scan.id), "shown_in": "export"}) in patient_events(db)


def test_a_damaged_value_does_not_break_the_export(
    client: TestClient, db: Session, scan: Scan
) -> None:
    save(client, scan)
    damage(db)
    answer = client.post("/auth/me/export", json={"password": PASSWORD})
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    folder = f"scans/{scan.created_at:%Y-%m-%d}_{scan.id}/"
    result = json.loads(archive.read(folder + "result.json"))
    assert result["files_that_could_not_be_read"] == ["patient_details.json"]


def test_deleting_the_scan_deletes_them(client: TestClient, db: Session, scan: Scan) -> None:
    save(client, scan)
    assert client.delete(f"/scans/{scan.id}").status_code == 204
    assert records(db) == []
    assert patient_events(db)[-1] == ("deleted", {"scan_id": str(scan.id)})


def test_deleting_the_account_deletes_them(client: TestClient, db: Session, scan: Scan) -> None:
    save(client, scan)
    proof = {"password": PASSWORD, "confirm": True}
    answer = client.post("/auth/me/delete", json=proof)
    assert answer.status_code == 204, answer.text
    assert records(db) == []
    assert patient_events(db)[-1] == ("deleted", {"scans": 1})

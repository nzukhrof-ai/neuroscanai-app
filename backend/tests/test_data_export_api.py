"""POST /auth/me/export: everything of one user and nothing of anyone else, honest about what is not
known, and whole or not at all. Real database, Redis, worker and child; synthetic data only."""

import gzip
import io
import json
import socket
import threading
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import nibabel as nib
import pyotp
import pytest
import uvicorn
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.account import ZipResponse
from app.api.cookies import ACCESS_COOKIE
from app.core import permissions
from app.core.config import Settings
from app.core.file_crypto import CHUNK_BYTES
from app.core.permissions import Action
from app.core.rate_limit import Limit
from app.core.time import utcnow
from app.inference.contract import TumorLabel
from app.main import create_app
from app.models import (
    Analysis,
    ExternalIdentity,
    FileKind,
    IdentityProvider,
    Scan,
    UploadFormat,
    User,
)
from app.reports.review import DRAFT_MARK
from app.schemas.scans import DISCLAIMER, ORIENTATION_NOTICE
from app.services import data_export
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore
from app.worker.process import process_scan
from app.worker.report_job import process_report
from tests import synthetic
from tests.conftest import ApiFactory
from tests.fake_two_d import FakeTwoD
from tests.helpers import (
    NO_3D,
    PASSWORD,
    add_user,
    audit_events,
    store_queued_scan,
    turn_on_2fa,
    upload_study,
)
from tests.test_llm_writer import FakeModel, reply
from tests.test_llm_writer import writer as llm_writer
from tests.test_reports_api import ask_and_write, queued
from tests.test_reports_api import finished_scan as scan_with_card
from tests.test_scan_files_api import MASTER, damage_image, finished_scan, sign_in

EXPORT = "/auth/me/export"
PROOF = {"password": PASSWORD}


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


@pytest.fixture
def user(client: TestClient, db: Session) -> User:
    return sign_in(client, db)


def set_facts(db: Session, scan: Scan) -> None:
    """finished_scan of the file tests stores only the mask's name; a result needs a whole card."""
    analysis = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id)).one()
    analysis.facts = {
        "input_type": "3d_volume",
        "is_brain_mri": True,
        "tumor_present": True,
        "tumor_type": {"label": TumorLabel.GLIOMA.value, "confidence": 0.9, "uncertain": False},
        "hemisphere": "left",
        "regions": ["frontal lobe"],
        "volume_ml": 24.1,
        **analysis.facts,
    }
    db.commit()


def whole_scan(db: Session, store: FileStore, user: User, **changes: Any) -> Scan:
    scan = finished_scan(db, store, user, **changes)
    set_facts(db, scan)
    return scan


def export(client: TestClient) -> zipfile.ZipFile:
    response = client.post(EXPORT, json=PROOF)
    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert archive.testzip() is None  # every checksum fits
    return archive


def folder(scan: Scan) -> str:
    return f"scans/{scan.created_at:%Y-%m-%d}_{scan.id}/"


def result_of(archive: zipfile.ZipFile, scan: Scan) -> dict[str, Any]:
    content: dict[str, Any] = json.loads(archive.read(folder(scan) + "result.json"))
    return content


# ---------------------------------------------------------------- what is inside


def test_an_empty_account(client: TestClient, db: Session, user: User) -> None:
    response = client.post(EXPORT, json=PROOF)
    assert response.headers["content-type"] == "application/zip"
    assert "content-length" not in response.headers
    assert f"neuroscanai-data-{utcnow():%Y-%m-%d}.zip" in response.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert archive.namelist() == ["README.txt", "account.json", "security-log.json"]
    assert DISCLAIMER in archive.read("README.txt").decode()


def test_account_holds_what_we_know_but_no_secrets(
    client: TestClient, db: Session, user: User
) -> None:
    db.add(
        ExternalIdentity(
            user_id=user.id, provider=IdentityProvider.GOOGLE, subject="1234", email="g@example.com"
        )
    )
    db.commit()
    text = export(client).read("account.json").decode()
    account = json.loads(text)
    assert (account["email"], account["role"]) == ("clinician@example.com", "clinician")
    assert account["privacy_notice_accepted_at"] is not None
    assert account["linked_accounts"][0]["account_id"] == "1234"
    assert len(account["sessions"]) == 1
    assert account["sessions"][0]["browser"] == "testclient"
    assert user.password_hash is not None
    assert user.password_hash not in text
    assert not any(word in text for word in ("hash", "secret", "token"))


def test_files_come_out_as_they_went_in(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    image = bytes(range(256)) * 10_000
    assert len(image) > 2 * CHUNK_BYTES
    scan = whole_scan(db, store, user, image=image)
    archive = export(client)
    assert archive.read(folder(scan) + "image.nii.gz") == image
    assert archive.read(folder(scan) + "outline.nii.gz") == b"synthetic mask bytes"
    result = result_of(archive, scan)
    assert result["files"] == ["image.nii.gz", "outline.nii.gz"]
    assert result["files_that_could_not_be_read"] == []
    assert result["facts"]["volume_ml"] == 24.1
    assert result["disclaimer"] == DISCLAIMER
    assert result["analyzer"] == {
        "name": "mock-1",
        "mock": True,
        "files": [],
        "gate": None,
        **NO_3D,
    }


def test_the_technical_details_are_inside_in_full(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    """The page leaves them out, so the export has everything that was stored (D179)."""
    scan = whole_scan(db, store, user)
    assert result_of(export(client), scan)["technical_details"] is None  # the mock stores none
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    stored = {"files": [], "segmentation": {"setting": "B", "seconds": 355.1, "folds": [0, 1]}}
    analysis.model_details = stored
    db.commit()
    assert result_of(export(client), scan)["technical_details"] == stored


def test_a_report_is_inside_as_data_and_as_pdf(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = scan_with_card(db, store, user)
    ask_and_write(client, db, store, scan)
    archive = export(client)
    report = json.loads(archive.read(folder(scan) + "report.json"))
    shown = client.get(f"/scans/{scan.id}/report").json()
    assert report == shown  # with every notice and status of the page
    pages = PdfReader(io.BytesIO(archive.read(folder(scan) + "report.pdf"))).pages
    assert "Decision support only." in " ".join(page.extract_text() for page in pages)
    assert all(DRAFT_MARK in " ".join(page.extract_text().split()) for page in pages)  # D246


def test_the_raw_draft_is_in_the_export_and_nowhere_else(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:  # D200
    scan = scan_with_card(db, store, user)
    report_id = queued(client, db, scan)
    model = FakeModel(
        reply(["A tumor is seen in the right occipital lobe.", "A tumor is seen."], ["Glioma."])
    )
    process_report(db, store, report_id, writer=llm_writer(model))
    page = client.get(f"/scans/{scan.id}/report")
    assert "occipital" not in page.text and "raw_draft" not in page.text
    archive = export(client)
    assert b"occipital" not in archive.read(folder(scan) + "report.json")
    draft = json.loads(archive.read(folder(scan) + "report_draft.json"))
    assert draft["note"].startswith("This is what the language model wrote")
    assert (draft["checker"], draft["writer"]["llm_model"]) == ("cgvm-1", "llama3.1:8b")
    first, second = draft["sentences"][:2]
    assert (first["fate"], first["reason"]) == ("removed", "claim not on the facts card")
    assert first["check"]["status"] == "contradicted"
    assert (second["fate"], second["reason"]) == ("kept", None)
    assert "report_draft.json" in result_of(archive, scan)["files"]


def test_another_users_data_is_never_inside(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    other = add_user(db, "other@example.com")
    foreign = whole_scan(db, store, other)
    mine = whole_scan(db, store, user)
    response = client.post(EXPORT, json=PROOF)
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert [n for n in names if str(mine.id) in n]
    assert not [n for n in names if str(foreign.id) in n]
    assert b"other@example.com" not in export(client).read("account.json")


def test_scans_without_a_result_are_listed_and_the_raw_upload_is_not_inside(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = Scan(owner_id=user.id, upload_format=UploadFormat.DICOM, upload_bytes=3)
    db.add(scan)
    db.flush()
    with store.create(db, owner_id=user.id, scan_id=scan.id, kind=FileKind.QUARANTINE) as out:
        out.write(b"RAW")
    db.commit()
    archive = export(client)
    assert [n for n in archive.namelist() if n.startswith("scans/")] == [
        folder(scan) + "result.json"
    ]
    result = result_of(archive, scan)
    assert (result["status"], result["facts"], result["orientation"]) == ("queued", None, None)
    assert result["mri_sequence"] is None


# ---------------------------------------------------------------- what must not be claimed


@pytest.mark.parametrize(
    ("upload", "known", "codes"),
    [
        (synthetic.study_niftis(codes=(1, 1)), True, (1, 1)),  # a 3D study: T1C and T2
        (synthetic.study_niftis(codes=(0, 0)), False, (0, 0)),
        (synthetic.dicom_slice(), True, (1, 1)),
        (synthetic.dicom_slice(geometry=False), False, (0, 0)),
        (synthetic.png(), False, (0, 0)),
    ],
)
def test_orientation_is_never_claimed_without_a_record(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    upload: bytes | tuple[bytes, bytes],
    known: bool,
    codes: tuple[int, int],
) -> None:
    """From the upload to the zip, with the real child. Checks every NIfTI file in the zip."""
    if isinstance(upload, tuple):
        upload_study(client, *upload)
    else:
        store_queued_scan(db, store, user, upload)  # DICOM: a result from before D192
    scan = db.scalars(select(Scan)).one()
    process_scan(db, store, scan.id, two_d=FakeTwoD())  # 2D images: a stand-in for the models
    db.refresh(scan)
    archive = export(client)
    result = result_of(archive, scan)
    assert result["orientation"]["known"] is known
    picture = scan.upload_format is UploadFormat.PNG
    assert (result["orientation_warning"] == ORIENTATION_NOTICE) is (not known and not picture)
    for name in result["files"]:
        if name.endswith(".nii.gz"):
            content = gzip.decompress(archive.read(folder(scan) + name))
            header = nib.Nifti1Image.from_bytes(content).header
            assert (int(header["qform_code"]), int(header["sform_code"])) == codes, name
    if isinstance(upload, tuple):
        assert "image_t2.nii.gz" in result["files"]


def test_a_study_exports_both_sequences_labelled(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    upload_study(client, *synthetic.study_niftis())
    scan = db.scalars(select(Scan)).one()
    process_scan(db, store, scan.id)
    archive = export(client)
    result = result_of(archive, scan)
    assert {"image.nii.gz", "image_t2.nii.gz"} <= set(result["files"])
    assert result["mri_sequence"] == {
        "label": "t1c",
        "known": True,
        "note": data_export.STUDY_SEQUENCE_NOTE,
    }
    assert result["study"]["sequences"] == ["t1c", "t2"]
    assert result["study"]["match_warning"] is not None  # NIfTI records no patient or study
    t1c = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read(folder(scan) + "image.nii.gz")))
    t2 = nib.Nifti1Image.from_bytes(gzip.decompress(archive.read(folder(scan) + "image_t2.nii.gz")))
    assert t1c.shape == t2.shape


def test_the_sequence_is_marked_as_not_known(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = whole_scan(db, store, user)
    archive = export(client)
    assert result_of(archive, scan)["mri_sequence"] == {
        "label": "t1c",
        "known": False,
        "note": data_export.SEQUENCE_NOTE,
    }
    readme = archive.read("README.txt").decode()
    assert "For any other scan it is not\n  known" in readme
    assert 'the label "t1c" is only the app\'s default' in readme


# ---------------------------------------------------------------- damage, limits, rights


def test_a_damaged_file_is_named_and_the_rest_is_exported(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    damaged = whole_scan(db, store, user, image=bytes(2 * CHUNK_BYTES))
    damage_image(db, store)  # in its last piece, so only a full check finds it
    sound = whole_scan(db, store, user)
    archive = export(client)
    result = result_of(archive, damaged)
    assert result["files"] == ["outline.nii.gz"]
    assert result["files_that_could_not_be_read"] == ["image.nii.gz"]
    assert folder(damaged) + "image.nii.gz" not in archive.namelist()
    assert result_of(archive, sound)["files"] == ["image.nii.gz", "outline.nii.gz"]


def test_a_damaged_report_is_named(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = scan_with_card(db, store, user)
    record = ask_and_write(client, db, store, scan)
    assert record.file_id is not None
    store.path_for(record.file_id).unlink()
    result = result_of(export(client), scan)
    assert result["files_that_could_not_be_read"] == ["report.json", "report.pdf"]


def test_an_export_that_breaks_off_never_looks_complete(settings: Settings) -> None:
    """Against a real server: the size is not announced, so only the way the reply ends can tell.
    The whole app, middleware included, with a route whose body fails halfway."""
    app = create_app(settings)

    def body(fail: bool) -> Iterator[bytes]:
        yield b"start of a zip"
        if fail:
            raise OSError

    app.add_api_route("/whole", lambda: ZipResponse(body(False)), response_model=None)
    app.add_api_route("/broken", lambda: ZipResponse(body(True)), response_model=None)
    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_level="critical"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        assert httpx2.get(f"{address}/whole", timeout=20).content == b"start of a zip"
        with pytest.raises(httpx2.RemoteProtocolError):
            httpx2.get(f"{address}/broken", timeout=20)
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        listener.close()


def test_export_needs_a_session_the_right_and_is_limited(
    client: TestClient, db: Session, user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(data_export, "EXPORTS_PER_USER", Limit("export-test", 1, 3600))
    assert client.post(EXPORT, json=PROOF).status_code == 200
    limited = client.post(EXPORT, json=PROOF)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0

    rules = {**permissions._RULES, Action.EXPORT_DATA: frozenset[Any]()}
    monkeypatch.setattr(permissions, "_RULES", rules)
    assert client.post(EXPORT, json=PROOF).status_code == 403
    client.cookies.delete(ACCESS_COOKIE)
    assert client.post(EXPORT, json=PROOF).status_code == 401


def test_export_is_audited_once(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    whole_scan(db, store, user)
    export(client)
    entries = [e for e in audit_events(db) if e.event_type == "account.data_exported"]
    assert [(e.actor_user_id, dict(e.details)) for e in entries] == [(user.id, {"scans": 1})]


# ---------------------------------------------------------------- the owner, and their own log


def test_export_asks_for_the_password_and_counts_wrong_ones(
    client: TestClient, db: Session, user: User
) -> None:
    missing = client.post(EXPORT, json={})
    wrong = client.post(EXPORT, json={"password": "not the password"})
    assert (missing.status_code, wrong.status_code) == (401, 401)
    assert wrong.json() == {"detail": "Password is incorrect."}
    db.refresh(user)
    assert user.failed_login_count == 2
    assert not [e for e in audit_events(db) if e.event_type == "account.data_exported"]
    assert client.get(EXPORT).status_code == 405  # no link can start an export


def test_export_asks_for_a_code_when_the_app_is_on(
    client: TestClient, db: Session, user: User, settings: Settings
) -> None:
    secret = turn_on_2fa(db, settings, user)
    no_code = client.post(EXPORT, json=PROOF)
    assert no_code.json() == {"detail": "Enter a code from your authenticator app."}
    assert no_code.status_code == 401
    db.refresh(user)
    assert user.failed_login_count == 0  # nothing was guessed
    assert client.post(EXPORT, json={**PROOF, "code": "000000"}).status_code == 401
    good = {**PROOF, "code": pyotp.TOTP(secret).now()}
    assert client.post(EXPORT, json=good).status_code == 200
    assert client.post(EXPORT, json=good).status_code == 401  # a code works once


def test_the_export_holds_ones_own_security_log_and_nobody_elses(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    other = add_user(db, "other@example.com")
    record_event(db, AuditEvent.LOGIN_SUCCEEDED, actor_user_id=other.id, details={"ip": "9.9.9.9"})
    record_event(db, AuditEvent.LOGIN_FAILED, details={"reason": "unknown_email", "ip": "8.8.8.8"})
    record_event(db, AuditEvent.PASSWORD_RESET_COMPLETED, actor_user_id=user.id)
    record_event(db, AuditEvent.SCAN_UPLOADED, actor_user_id=user.id, details={"bytes": 1})
    for about in (user, other):
        record_event(
            db,
            AuditEvent.ROLE_CHANGED,
            actor_user_id=other.id,
            details={
                "user": str(about.id),
                "from": "clinician",
                "to": "researcher",
                "ip": "7.7.7.7",
            },
        )
    # An entry the user made about someone else is not about this account.
    record_event(
        db, AuditEvent.TWO_FACTOR_RESET, actor_user_id=user.id, details={"user": str(other.id)}
    )
    db.commit()

    text = export(client).read("security-log.json").decode()
    entries = json.loads(text)
    assert [entry["event"] for entry in entries] == [
        "auth.login_succeeded",
        "auth.password_reset_completed",
        "admin.role_changed",
    ]
    assert entries[0]["details"] == {"ip": "testclient"}
    assert entries[2]["details"] == {"by": "administrator", "from": "clinician", "to": "researcher"}
    assert str(other.id) not in text
    assert not any(ip in text for ip in ("7.7.7.7", "8.8.8.8", "9.9.9.9"))
    assert [e["event"] for e in json.loads(export(client).read("security-log.json"))][-1] == (
        "account.data_exported"
    )


def test_failed_attempts_stay_in_the_export_without_their_address(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    """D127: the address of a failed attempt may be somebody else's, so it stays out."""
    failures: list[tuple[AuditEvent, dict[str, str | int | bool | None]]] = [
        (AuditEvent.LOGIN_FAILED, {"reason": "wrong_password", "ip": "6.6.6.6"}),
        (AuditEvent.LOGIN_FAILED, {"reason": "wrong_code", "ip": "6.6.6.6"}),
        (AuditEvent.ACCOUNT_LOCKED, {"failures": 10, "minutes": 15, "ip": "6.6.6.6"}),
        (AuditEvent.REFRESH_TOKEN_REUSED, {"session": "s", "ip": "6.6.6.6"}),
    ]
    for event, details in failures:
        record_event(db, event, actor_user_id=user.id, details=details)
    record_event(db, AuditEvent.LOGIN_SUCCEEDED, actor_user_id=user.id, details={"ip": "5.5.5.5"})
    db.commit()

    text = export(client).read("security-log.json").decode()
    entries = json.loads(text)
    start = [entry["event"] for entry in entries].index("auth.login_failed")
    assert [entry["details"] for entry in entries[start : start + 5]] == [
        {"reason": "wrong_password"},
        {"reason": "wrong_code"},
        {"failures": 10, "minutes": 15},
        {"session": "s"},
        {"ip": "5.5.5.5"},
    ]
    assert "6.6.6.6" not in text

"""One 3D scan with everything the app can store about it: what the export holds, and that nothing
is left after deleting the scan or the account (M7). Synthetic data only."""

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models import Analysis, FileKind, MriSequence, ReportRecord, Scan, StoredFile, User
from app.services.audit import verify_chain
from app.services.storage import FileStore
from app.worker.report_job import process_report
from tests.conftest import ApiFactory
from tests.helpers import PASSWORD, add_user, audit_events
from tests.test_account_deletion_api import rows
from tests.test_data_export_api import set_facts
from tests.test_llm_writer import GOOD_BACKGROUND, FakeModel, reply
from tests.test_llm_writer import writer as llm_writer
from tests.test_scan_files_api import (
    MASTER,
    add_file,
    build_meshes,
    finished_scan,
    scan_3d,
    sign_in,
)
from tests.test_scan_list_api import files_on_disk

DRAFT_ONLY = "A tumor is seen in the right occipital lobe."
EDITED = "The smooth outline is that of a meningioma."
REVIEWER = "Dr. Example Reviewer"
PATIENT = "Test Patient 001"


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


def scan_with_everything(client: TestClient, db: Session, store: FileStore, user: User) -> Scan:
    """Two images, outline, 3D model, report with its raw draft and passages, an edit, an approval
    and patient details, through the app's own routes and jobs where there are any."""
    scan = scan_3d(db, store, user)
    scan.study_3d = True  # T1C and T2
    set_facts(db, scan)
    add_file(db, store, scan, FileKind.IMAGE, b"made-up t2", MriSequence.T2)
    db.commit()
    code, _ = build_meshes(db, store)
    assert code == 0

    url = f"/scans/{scan.id}"
    assert client.post(f"{url}/report").status_code == 202
    record = db.scalars(select(ReportRecord).join(Analysis).where(Analysis.scan_id == scan.id))
    model = FakeModel(reply([DRAFT_ONLY, "A tumor is seen."], ["Glioma."], [GOOD_BACKGROUND]))
    process_report(db, store, record.one().id, writer=llm_writer(model))
    db.expire_all()

    saved = client.put(f"{url}/patient-details", json={"name": PATIENT, "patient_id": "TEST-0001"})
    assert saved.status_code == 200, saved.text

    def version() -> str:
        return str(client.get(f"{url}/report").json()["review"]["version"])

    edit = {"section": "findings", "index": 0, "text": EDITED, "version": version()}
    edited = client.post(f"{url}/report/edits", json={**edit, "confirm": True})
    assert edited.status_code == 200, edited.text
    approval = {"name": REVIEWER, "version": version(), "confirm": True}
    assert client.post(f"{url}/report/approval", json=approval).status_code == 200
    return scan


def test_everything_about_a_scan_is_exported_and_then_deleted(
    client: TestClient, db: Session, store: FileStore
) -> None:
    other = add_user(db, "other@example.com")
    finished_scan(db, store, other)
    user = sign_in(client, db)
    before = (rows(db), files_on_disk(store))
    scan = scan_with_everything(client, db, store, user)
    scan_id = scan.id

    # It really has everything: each kind of file, and a row in every table about a scan.
    stored = db.scalars(select(StoredFile).where(StoredFile.scan_id == scan_id)).all()
    kinds = sorted(f.kind.value for f in stored)
    assert kinds == ["image", "image", "mask", "mesh", "report"]
    about_accounts = {
        "users", "refresh_tokens", "email_tokens", "recovery_codes", "external_identities",
        "profile_photos", "trusted_devices",
    }  # fmt: skip
    for table in {t.name for t in Base.metadata.sorted_tables} - about_accounts - {"audit_log"}:
        assert rows(db)[table] > before[0][table], f"{table} is not covered: extend the test"

    # The export holds each item, or says how to make it again (the 3D model, D217).
    response = client.post("/auth/me/export", json={"password": PASSWORD})
    assert response.status_code == 200
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    [folder] = {n.rsplit("/", 1)[0] for n in archive.namelist() if n.startswith("scans/")}
    inside = {n.rsplit("/", 1)[1] for n in archive.namelist() if n.startswith("scans/")}
    assert {
        "result.json", "report.json", "report.pdf", "report_draft.json", "report_review.json",
    } <= inside  # fmt: skip
    assert len([n for n in inside if n.endswith(".nii.gz")]) == 3  # two images and the outline

    def text(name: str) -> str:
        return archive.read(f"{folder}/{name}").decode("utf-8")

    result = json.loads(text("result.json"))
    assert PATIENT in text("patient_details.json")
    assert [s["step"] for s in result["report_technical_details"]["steps"]] == [
        "writing",
        "checking",
    ]
    assert DRAFT_ONLY in text("report_draft.json")
    assert json.loads(text("report.json"))["report"]["source_details"]  # the passages used
    assert EDITED in text("report_review.json") and REVIEWER in text("report_review.json")
    [readme] = [n for n in archive.namelist() if n.lower().startswith("readme")]
    assert "3D model" in archive.read(readme).decode("utf-8")

    # Deleting the scan leaves nothing of it.
    assert client.delete(f"/scans/{scan_id}").status_code == 204
    db.expire_all()
    assert (rows(db), files_on_disk(store)) == before
    entry = audit_events(db)[-1]
    assert (entry.event_type, entry.actor_user_id) == ("scan.deleted", user.id)
    assert (entry.details["scan_id"], entry.details["files"]) == (str(scan_id), 5)

    # Deleting the account does the same for all of its scans.
    user_id = user.id
    for _ in range(2):
        scan_with_everything(client, db, store, user)
    proof = {"password": PASSWORD, "confirm": True}
    assert client.post("/auth/me/delete", json=proof).status_code == 204
    db.expire_all()
    left = rows(db)
    assert (left["users"], left["scans"], left["stored_files"]) == (1, 1, before[0]["stored_files"])
    assert all(left[t] == 0 for t in ("reports", "report_edits", "patient_details") if t in left)
    assert files_on_disk(store) == before[1]
    entry = audit_events(db)[-1]
    assert (entry.event_type, entry.actor_user_id) == ("account.deleted", user_id)
    assert (entry.details["scans"], entry.details["files"]) == (2, 10)

    # The log that stays has ids and counts only.
    log = json.dumps([dict(e.details) for e in audit_events(db)])
    assert not any(value in log for value in (DRAFT_ONLY, EDITED, REVIEWER, PATIENT))
    assert verify_chain(db).ok

# ruff: noqa: F811 - the fixtures of test_reports_api are imported
"""Editing and approving a report (D212 to D215): the AI's text stays, a sentence that does not fit
is warned about first, an edit ends an approval, and only the owner with the clinician role may.
Real database, real location and size check, made-up outline."""

import json
from contextlib import nullcontext
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pypdf import PdfReader
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.report_review import (
    CHANGED,
    LAST_SENTENCE,
    NO_PATIENT,
    NO_SENTENCE,
    NOT_A_SENTENCE,
    NOTHING_CHANGED,
)
from app.api.scans import SCAN_NOT_FOUND
from app.cli import run
from app.core.config import Settings
from app.inference.contract import FactsCard, TumorLabel
from app.models import (
    Analysis,
    InputType,
    ReportApprovalRecord,
    ReportEditRecord,
    ReportRecord,
    Scan,
    User,
    UserRole,
)
from app.reports.layout import LIMITATION_2D, LIMITATION_AI, LIMITATION_APPROVED, NOTE_2D
from app.reports.mock import MockReportWriter
from app.reports.review import DRAFT_BANNER, DRAFT_MARK, NOT_REVIEWED
from app.schemas.review import FIELD_ERRORS
from app.schemas.scans import DISCLAIMER, UNCERTAIN_NOTICE
from app.services.report_review import review_counts
from app.services.review_store import ApprovalText, ReviewVault
from app.services.storage import FileStore
from app.worker.report_job import process_report
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events
from tests.test_reports import card, disagree_card
from tests.test_reports_api import (  # noqa: F401
    client,
    finished_scan,
    sign_in,
    store,
    user,
)

NAME = "Dr. Example Reviewer"
PATIENT = {"name": "Test Patient 001", "patient_id": "TEST-0001"}
WRONG_SIDE = "The tumor is in the right frontal lobe."


def reported(
    api: TestClient, db: Session, files: FileStore, owner: User, facts: FactsCard | None = None
) -> Scan:
    scan = finished_scan(db, files, owner, facts or card())
    write(api, db, files, scan)
    return scan


def write(api: TestClient, db: Session, files: FileStore, scan: Scan) -> None:
    """The fixed sentences, without the test writer's deliberate mistake (D109)."""
    assert api.post(f"/scans/{scan.id}/report").status_code == 202
    record = db.scalars(select(ReportRecord).join(Analysis).where(Analysis.scan_id == scan.id))
    process_report(db, files, record.one().id, writer=MockReportWriter(deliberate_faults=False))
    db.expire_all()


def report(api: TestClient, scan: Scan) -> dict:  # type: ignore[type-arg]
    response = api.get(f"/scans/{scan.id}/report")
    assert response.status_code == 200, response.text
    return dict(response.json())


def edit(api: TestClient, scan: Scan, new: str | None, **more: object):  # type: ignore[no-untyped-def]
    body = {"section": "findings", "index": 0, "text": new, **more}
    body.setdefault("version", report(api, scan)["review"]["version"])
    return api.post(f"/scans/{scan.id}/report/edits", json=body)


def approve(api: TestClient, scan: Scan, version: str | None = None):  # type: ignore[no-untyped-def]
    version = version or report(api, scan)["review"]["version"]
    return api.post(f"/scans/{scan.id}/report/approval", json={"name": NAME, "version": version})


def identify(api: TestClient, scan: Scan, **details: object) -> None:
    """Without a name and a patient ID a report cannot be approved (D224)."""
    response = api.put(f"/scans/{scan.id}/patient-details", json=details or PATIENT)
    assert response.status_code == 200, response.text


def review_events(db: Session) -> list[tuple[str, dict[str, object]]]:
    names = ("report.edited", "report.approved", "report.approval_removed")
    db.expire_all()
    return [(e.event_type, dict(e.details)) for e in audit_events(db) if e.event_type in names]


def pdf_text(api: TestClient, scan: Scan) -> list[str]:
    response = api.get(f"/scans/{scan.id}/report/pdf")
    assert response.status_code == 200
    return [" ".join(p.extract_text().split()) for p in PdfReader(BytesIO(response.content)).pages]


# ---------------------------------------------------------------- editing


def test_an_edit_is_checked_and_stored_beside_the_ai_text(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    before = report(client, scan)
    assert before["review"]["status"] == NOT_REVIEWED
    first = before["document"]["findings"][0]
    assert first["place"] == {"section": "findings", "index": 0}

    new = "The tumor lies in the left frontal lobe."
    response = edit(client, scan, f"  {new} ")
    assert (response.status_code, response.json()) == (200, {"saved": True, "warnings": []})
    after = report(client, scan)
    shown = after["document"]["findings"][0]
    assert (shown["text"], shown["edited"], shown["check"]["status"]) == (new, True, "verified")
    assert after["report"] == before["report"] and after["checks"] == before["checks"]
    assert after["review"]["changed"] == 1
    assert after["review"]["version"] != before["review"]["version"]

    row = db.execute(text("SELECT * FROM report_edits")).mappings().one()
    assert all(new.encode() not in bytes(v) for v in row.values() if isinstance(v, bytes))
    assert (row["number"], row["status_before"], row["status_after"]) == (1, "verified", "verified")
    ((name, details),) = review_events(db)
    assert name == "report.edited"
    assert (details["edits"], details["warnings"]) == (1, 0)
    assert set(details) == {"scan_id", "report_id", "edits", "warnings"}


def test_a_contradiction_is_warned_about_and_saved_only_when_confirmed(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    response = edit(client, scan, WRONG_SIDE).json()
    assert response["saved"] is False
    (warning,) = response["warnings"]
    assert warning.startswith("This sentence does not match the measured tumor: ")
    assert "right frontal lobe" in warning
    assert report(client, scan)["review"]["changed"] == 0 and review_events(db) == []

    assert edit(client, scan, WRONG_SIDE, confirm=True).json()["saved"] is True
    body = report(client, scan)
    assert body["document"]["findings"][0]["check"]["status"] == "contradicted"
    assert body["contradicted"].startswith("1 sentence in this report is")
    record = db.scalars(select(ReportEditRecord)).one()
    assert record.warned_contradiction and not record.warned_type
    assert review_events(db)[0][1]["warnings"] == 1
    trail = client.get(f"/scans/{scan.id}/report/trail").json()
    assert trail["final"]["history"][0]["warnings"] == [warning]


def test_another_tumor_type_gives_the_same_warning(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    wrong = "The appearance suggests a meningioma."
    response = edit(client, scan, wrong).json()
    assert response == {
        "saved": False,
        "warnings": ["This sentence names meningioma, but the result is glioma."],
    }
    assert edit(client, scan, wrong, confirm=True).json()["saved"] is True
    record = db.scalars(select(ReportEditRecord)).one()
    assert record.warned_type and not record.warned_contradiction
    assert review_events(db)[0][1]["warnings"] == 1


def uncertain_with_classes(db: Session, scan: Scan) -> None:
    analysis = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id)).one()
    analysis.model_details = {
        "files": [],
        "classifier": {
            "probabilities": {
                "glioma": 0.62,
                "meningioma": 0.30,
                "pituitary": 0.06,
                "no_tumor": 0.02,
            },
            "temperature": 1.4,
            "calibrated": True,
        },
    }
    db.commit()


def test_an_uncertain_result_accepts_its_best_guess_and_runner_up(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user, card(confidence=0.62))
    uncertain_with_classes(db, scan)
    for fine in ("A glioma is most likely.", "A meningioma is also possible."):
        assert edit(client, scan, fine).json() == {"saved": True, "warnings": []}
    assert edit(client, scan, "A pituitary adenoma is possible.").json()["saved"] is False
    line = f"Most likely glioma (62%); meningioma also possible (30%). {UNCERTAIN_NOTICE}."
    assert report(client, scan)["type_line"] == line
    assert line in " ".join(pdf_text(client, scan))


def test_no_type_line_when_certain_or_when_the_checks_disagree(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    uncertain_with_classes(db, scan)
    assert report(client, scan)["type_line"] is None  # 93%: certain
    other = finished_scan(db, store, user, disagree_card())
    analysis = db.scalars(select(Analysis).where(Analysis.scan_id == other.id)).one()
    analysis.model_details = {
        "files": [],
        "presence": {"result": "checks_disagree"},
        "classifier": {"probabilities": {"pituitary": 0.98, "glioma": 0.02}, "temperature": 1.4},
    }
    db.commit()
    write(client, db, store, other)
    body = report(client, other)
    assert body["checks_disagree"] is not None and body["type_line"] is None


def test_a_sentence_can_be_removed_and_put_back_but_not_the_last_one(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    findings = report(client, scan)["document"]["findings"]
    for sentence in findings[1:]:
        index = sentence["place"]["index"]
        assert edit(client, scan, None, index=index).json()["saved"] is True
    refused = edit(client, scan, None)
    assert (refused.status_code, refused.json()["detail"]) == (409, LAST_SENTENCE)
    body = report(client, scan)
    assert [s["text"] for s in body["review"]["removed"]] == [s["text"] for s in findings[1:]]
    back = body["review"]["removed"][0]
    assert edit(client, scan, back["text"], index=back["index"], confirm=True).json()["saved"]
    now = report(client, scan)["document"]["findings"]
    assert [s["text"] for s in now] == [s["text"] for s in findings[:2]]
    assert now[1]["edited"] is False  # it reads as the AI wrote it


def test_a_refused_sentence_is_never_repeated(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    refused = {"detail": [{"loc": ["body", "text"], "msg": FIELD_ERRORS["text"]}]}
    for bad in ("", "   ", "One. Two.", "a" * 501, "سلام", 7):
        body = {"section": "findings", "index": 0, "text": bad, "version": "0.0"}
        response = client.post(f"/scans/{scan.id}/report/edits", json=body)
        assert (response.status_code, response.json()) == (422, refused)


def test_what_cannot_be_edited(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    body = report(client, scan)
    same = edit(client, scan, body["document"]["findings"][0]["text"])
    assert (same.status_code, same.json()["detail"]) == (422, NOTHING_CHANGED)
    nowhere = edit(client, scan, "A new sentence.", index=29)
    assert (nowhere.status_code, nowhere.json()["detail"]) == (404, NO_SENTENCE)
    closing = len(body["report"]["impression"]) - 1  # the app's own old closing line
    hidden = edit(client, scan, "Nothing.", section="impression", index=closing)
    assert (hidden.status_code, hidden.json()["detail"]) == (404, NO_SENTENCE)
    old = edit(client, scan, "The outline is smooth.", version="7.0")
    assert (old.status_code, old.json()["detail"]) == (409, CHANGED)
    impossible = edit(client, scan, f"The volume is {'9' * 400} mL.")
    assert (impossible.status_code, impossible.json()["detail"]) == (422, NOT_A_SENTENCE)
    assert db.scalars(select(ReportEditRecord)).all() == []


# ---------------------------------------------------------------- approving


def test_approval_is_shown_everywhere_and_an_edit_removes_it(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    pages = pdf_text(client, scan)
    assert all(NOT_REVIEWED in page and DISCLAIMER in page for page in pages)
    assert LIMITATION_AI in " ".join(pages)
    assert DRAFT_BANNER in pages[0] and all(DRAFT_MARK in page for page in pages)  # D246
    assert report(client, scan)["draft_banner"] == DRAFT_BANNER

    new = "The tumor lies in the left frontal lobe."
    edit(client, scan, new)
    identify(client, scan)
    assert approve(client, scan).status_code == 200
    assert approve(client, scan).status_code == 200  # again: nothing more happens
    body = report(client, scan)
    assert body["review"]["approved"] is True and body["draft_banner"] is None
    assert body["review"]["status"].startswith(f"Reviewed and approved by {NAME} on ")
    assert body["review"]["suggested_name"] == NAME
    assert body["document"]["limitations"] == [LIMITATION_APPROVED]
    pages = pdf_text(client, scan)
    everything = " ".join(pages)
    assert body["review"]["status"] in everything and new in everything
    assert NOT_REVIEWED not in everything and LIMITATION_AI not in everything
    assert DRAFT_BANNER not in everything and DRAFT_MARK not in everything
    downloads = [e for e in audit_events(db) if e.event_type == "report.downloaded"]
    assert [e.details["draft"] for e in downloads] == [True, False]
    assert all("Reviewed and approved" in page and DISCLAIMER in page for page in pages)
    row = db.execute(text("SELECT * FROM report_approvals")).mappings().one()
    assert all(NAME.encode() not in bytes(v) for v in row.values() if isinstance(v, bytes))

    edit(client, scan, "The outline is smooth.")
    body = report(client, scan)
    assert (body["review"]["approved"], body["review"]["status"]) == (False, NOT_REVIEWED)
    assert body["review"]["suggested_name"] == NAME
    events = review_events(db)
    assert [name for name, _ in events] == [
        "report.edited",
        "report.approved",
        "report.edited",
        "report.approval_removed",
    ]
    assert events[-1][1]["because"] == "edit"
    assert new not in json.dumps(events) and NAME not in json.dumps(events)


def test_changed_patient_details_remove_the_approval(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    old = report(client, scan)["review"]["version"]
    details = PATIENT
    url = f"/scans/{scan.id}/patient-details"
    assert client.put(url, json=details).status_code == 200
    # The page still shows the old header, so it cannot be approved from there.
    assert approve(client, scan, old).json()["detail"] == CHANGED
    assert approve(client, scan).status_code == 200
    assert client.put(url, json=details).status_code == 200  # nothing changed
    assert report(client, scan)["review"]["approved"] is True
    assert client.put(url, json={**PATIENT, "name": "Test Patient 002"}).status_code == 200
    assert report(client, scan)["review"]["approved"] is False
    assert review_events(db)[-1][1]["because"] == "patient_details"
    assert approve(client, scan).status_code == 200
    assert client.delete(url).status_code == 204
    assert report(client, scan)["review"]["approved"] is False


def test_a_report_without_the_patients_name_and_id_is_not_approved(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    """Refused by the server, whatever the page does (D224). The draft PDF stays available."""
    scan = reported(client, db, store, user)
    url = f"/scans/{scan.id}/patient-details"

    def refused() -> None:
        assert report(client, scan)["review"]["needs_patient_details"] is True
        response = approve(client, scan)
        assert (response.status_code, response.json()["detail"]) == (409, NO_PATIENT)
        assert db.scalars(select(ReportApprovalRecord)).all() == []

    refused()
    assert all(NOT_REVIEWED in page for page in pdf_text(client, scan))
    for incomplete in ({"name": "Test Patient 001"}, {"patient_id": "TEST-0001", "age": 54}):
        identify(client, scan, **incomplete)
        refused()
    identify(client, scan)
    db.execute(text("UPDATE patient_details SET sealed = 'damaged'"))
    db.commit()
    refused()
    assert review_events(db) == []

    identify(client, scan)  # age and sex stay optional
    assert report(client, scan)["review"]["needs_patient_details"] is False
    assert approve(client, scan).status_code == 200
    assert client.delete(url).status_code == 204
    refused_again = approve(client, scan)
    assert refused_again.json()["detail"] == NO_PATIENT


def test_a_report_approved_before_the_rule_stays_approved(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    identify(client, scan)
    assert approve(client, scan).status_code == 200
    # As stored before D224: approved, and nobody had entered who the patient is.
    db.execute(text("DELETE FROM patient_details"))
    db.commit()
    body = report(client, scan)["review"]
    assert (body["approved"], body["needs_patient_details"]) == (True, True)


def test_a_2d_report_approved_before_the_new_wording_keeps_its_words(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    settings: Settings,
) -> None:  # D236
    scan = reported(client, db, store, user, card(input_type=InputType.IMAGE_2D))
    identify(client, scan)
    volume = "The volume cannot be measured on a 2D image."

    def texts() -> list[str]:
        return [s["text"] for s in report(client, scan)["document"]["findings"]]

    assert NOTE_2D in texts() and volume not in texts()
    assert approve(client, scan).status_code == 200
    assert NOTE_2D in texts() and volume not in texts()  # approved as it was read

    # As stored before D236: an approval with nothing but the name.
    class NameOnly(BaseModel):
        name: str

    record = db.scalars(select(ReportApprovalRecord)).one()
    vault = ReviewVault(settings.master_key_bytes)
    # Approved between D236 and D245: that note, word for word.
    second = ApprovalText(name=NAME, wording=2)
    record.wrapped_key, record.sealed = vault.seal(record.id, second)
    db.commit()
    assert NOTE_2D.removesuffix(".") + " or specialist review." in texts()

    record.wrapped_key, record.sealed = vault.seal(record.id, NameOnly(name=NAME))
    db.commit()
    assert report(client, scan)["review"]["approved"] is True
    assert volume in texts() and NOTE_2D not in texts()
    assert LIMITATION_2D in report(client, scan)["document"]["limitations"]
    assert volume in " ".join(pdf_text(client, scan))

    edit(client, scan, "The outline is smooth.")  # ends the approval: the current words again
    assert NOTE_2D in texts() and volume not in texts()


@pytest.mark.parametrize(
    "facts",
    [
        card(input_type=InputType.IMAGE_2D),
        card(input_type=InputType.IMAGE_2D, label=TumorLabel.NO_TUMOR),
        card(label=TumorLabel.NO_TUMOR),
    ],
    ids=["2d", "2d no tumor", "3d no tumor"],
)
def test_a_place_or_size_in_an_edit_still_cannot_be_verified(
    client: TestClient, db: Session, store: FileStore, user: User, facts: FactsCard
) -> None:  # D245: the rows are gone, the check is not
    scan = reported(client, db, store, user, facts)
    for claim in (
        "The lesion is in the left hemisphere.",
        "The lesion lies in the frontal lobe.",
        "The lesion has a volume of 24 mL.",
    ):
        saved = edit(client, scan, claim)
        if saved.status_code == 409:  # "Save anyway"
            saved = edit(client, scan, claim, confirm=True)
        assert saved.status_code == 200, saved.text
        shown = report(client, scan)["document"]["findings"][0]
        assert shown["text"] == claim
        assert shown["check"]["status"] == "cannot_verify", claim


# ---------------------------------------------------------------- the trail


def test_the_trail_is_audited_and_never_opens_the_patient_details(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = finished_scan(db, store, user, card())
    url = f"/scans/{scan.id}/report/trail"
    assert client.get(url).status_code == 404  # no report yet
    assert client.post(f"/scans/{scan.id}/report").status_code == 202
    assert client.get(url).status_code == 409
    write(client, db, store, scan)
    details = {"name": "Test Patient 001"}
    assert client.put(f"/scans/{scan.id}/patient-details", json=details).status_code == 200
    seen = len(audit_events(db))
    response = client.get(url)
    assert response.status_code == 200 and "Test Patient" not in response.text
    db.expire_all()
    assert [e.event_type for e in audit_events(db)[seen:]] == ["report.viewed"]
    regions = client.get("/scans/atlas-regions")
    assert (regions.status_code, regions.content[:2]) == (200, b"\x1f\x8b")


# ---------------------------------------------------------------- who may


def test_a_researcher_reads_the_report_but_cannot_review_it(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    user.role = UserRole.RESEARCHER  # admins too: tests/test_permissions.py
    db.commit()
    assert report(client, scan)["review"]["can_review"] is False
    assert all(DRAFT_MARK in page for page in pdf_text(client, scan))  # nobody can approve it: D246
    assert client.get(f"/scans/{scan.id}/report/trail").status_code == 403
    assert client.get("/scans/atlas-regions").status_code == 403
    assert edit(client, scan, "The outline is smooth.").status_code == 403
    assert approve(client, scan).status_code == 403
    back = client.post(f"/scans/{scan.id}/report/approval/went-back", json={"version": "0.0"})
    assert back.status_code == 403


def test_nobody_else_reaches_a_report(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    scan = reported(client, db, store, user)
    add_user(db, "other@example.com")
    login = {"email": "other@example.com", "password": PASSWORD}
    assert client.post("/auth/login", json=login).status_code == 200
    body = {"section": "findings", "index": 0, "text": "The outline is smooth.", "version": "0.0"}
    for response in (
        client.get(f"/scans/{scan.id}/report/trail"),
        client.post(f"/scans/{scan.id}/report/edits", json=body),
        approve(client, scan, "0.0"),
        client.post(f"/scans/{scan.id}/report/approval/went-back", json={"version": "0.0"}),
    ):
        assert (response.status_code, response.json()["detail"]) == (404, SCAN_NOT_FOUND)


def test_a_damaged_edit_is_never_hidden(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
) -> None:
    """The AI's sentence must not come back as if nobody had changed it."""
    scan = reported(client, db, store, user)
    edit(client, scan, "The outline is smooth.")
    db.execute(text("UPDATE report_edits SET sealed = 'damaged'"))
    db.commit()
    assert client.get(f"/scans/{scan.id}/report").status_code == 500
    assert client.get(f"/scans/{scan.id}/report/pdf").status_code == 500


# ---------------------------------------------------------------- export, deletion, counts


def test_edits_and_approvals_are_exported_counted_and_deleted(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    outbox: Outbox,
) -> None:
    scan = reported(client, db, store, user)
    edit(client, scan, "The outline is smooth.")
    edit(client, scan, WRONG_SIDE, confirm=True)
    edit(client, scan, None, index=1)
    identify(client, scan)
    assert approve(client, scan).status_code == 200

    printed: list[str] = []
    status = run(
        ["review-stats"],
        session_factory=lambda: nullcontext(db),
        mailer=outbox,
        origin="http://localhost:3000",
        store=store,
        out=printed.append,
    )
    assert status == 0
    assert "sentences changed: 2" in printed and "edits: 3" in printed
    assert "edits saved after a warning: 1" in printed
    assert "edits that removed a sentence: 1" in printed
    assert "reports approved now: 1" in printed

    exported = client.post("/auth/me/export", json={"password": PASSWORD})
    assert exported.status_code == 200
    archive = ZipFile(BytesIO(exported.content))
    name = next(n for n in archive.namelist() if n.endswith("report_review.json"))
    rows = json.loads(archive.read(name))
    assert [e["new"] for e in rows["edits"]] == ["The outline is smooth.", WRONG_SIDE, None]
    assert rows["approvals"][0]["name"] == NAME

    assert client.delete(f"/scans/{scan.id}").status_code == 204
    db.expire_all()
    assert db.scalars(select(ReportEditRecord)).all() == []
    assert db.scalars(select(ReportApprovalRecord)).all() == []


# ---------------------------------------------------------------- the warning before approving


def warning_events(db: Session) -> list[tuple[object, object]]:
    db.expire_all()
    found = [e for e in audit_events(db) if e.event_type == "report.approval_warning"]
    assert all(set(e.details) == {"scan_id", "report_id", "kinds", "choice"} for e in found)
    return [(e.details["kinds"], e.details["choice"]) for e in found]


def send_approval(api: TestClient, scan: Scan, **more: object) -> dict:  # type: ignore[type-arg]
    version = report(api, scan)["review"]["version"]
    body = {"name": NAME, "version": version, **more}
    answer = api.post(f"/scans/{scan.id}/report/approval", json=body)
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


@pytest.mark.parametrize(
    ("facts", "sentence", "kind", "warning"),
    [
        (
            card(label=TumorLabel.NO_TUMOR, confidence=0.98),
            "Tumor detected in the scan.",
            "tumor_presence",
            "Your edit says a tumor is present; the analysis found no tumor (98%).",
        ),
        (
            card(confidence=0.93),
            "This is a meningioma.",
            "tumor_type",
            "Your edit names meningioma; the analysis found glioma (93%).",
        ),
        (
            card(confidence=0.6),
            "No tumor is seen.",
            "tumor_presence",
            "Your edit says there is no tumor; the analysis found glioma (60%, uncertain).",
        ),
    ],
)
def test_an_edit_against_the_analysis_asks_before_approving_and_never_blocks(
    client: TestClient,
    db: Session,
    store: FileStore,
    user: User,
    facts: FactsCard,
    sentence: str,
    kind: str,
    warning: str,
) -> None:  # D247
    scan = reported(client, db, store, user, facts)
    identify(client, scan)
    first = edit(client, scan, sentence).json()
    assert first["saved"] is False and len(first["warnings"]) == 1  # "Save anyway"
    assert edit(client, scan, sentence, confirm=True).json()["saved"] is True

    for _ in range(2):  # asked again without an answer: one warning, one entry
        assert send_approval(client, scan) == {"approved": False, "warnings": [warning]}
    assert report(client, scan)["review"]["approved"] is False
    assert warning_events(db) == [(kind, "shown")]

    version = report(client, scan)["review"]["version"]
    back = f"/scans/{scan.id}/report/approval/went-back"
    for _ in range(2):  # the second one finds no open warning
        assert client.post(back, json={"version": version}).status_code == 204
    assert report(client, scan)["review"]["approved"] is False
    assert client.post(back, json={"version": "9.9"}).status_code == 409

    assert send_approval(client, scan)["approved"] is False
    assert send_approval(client, scan, confirm=True) == {"approved": True, "warnings": []}
    assert report(client, scan)["review"]["approved"] is True
    choices = ["shown", "went_back", "shown", "approved"]
    assert warning_events(db) == [(kind, choice) for choice in choices]

    final = client.get(f"/scans/{scan.id}/report/trail").json()["final"]
    assert [(w["warnings"], w["choice"]) for w in final["approval_warnings"]] == [
        ([warning], "Went back"),
        ([warning], "Approved anyway"),
    ]
    # The log has neither the sentence nor the warning, and the table keeps them encrypted.
    log = json.dumps([e.details for e in audit_events(db)])
    assert sentence not in log and "Your edit" not in log
    for row in db.execute(text("SELECT * FROM report_approval_warnings")).mappings():
        assert all(b"Your edit" not in bytes(v) for v in row.values() if isinstance(v, bytes))


def test_confirming_without_having_been_asked_is_recorded_too(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:  # D247
    scan = reported(client, db, store, user)
    identify(client, scan)
    edit(client, scan, "This is a meningioma.", confirm=True)
    assert send_approval(client, scan, confirm=True)["approved"] is True
    assert warning_events(db) == [("tumor_type", "shown"), ("tumor_type", "approved")]


def test_when_the_checks_disagree_the_warning_has_no_percentage(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:  # D191
    scan = reported(client, db, store, user, disagree_card())
    analysis = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id)).one()
    analysis.model_details = {"files": [], "presence": {"result": "checks_disagree"}}
    db.commit()
    identify(client, scan)
    edit(client, scan, "This is a meningioma.", confirm=True)
    assert send_approval(client, scan)["warnings"] == [
        "Your edit names meningioma; the two checks of the analysis disagree."
    ]


@pytest.mark.parametrize("sentence", ["The outline is smooth.", None])
def test_other_edits_and_removed_sentences_ask_nothing(
    client: TestClient, db: Session, store: FileStore, user: User, sentence: str | None
) -> None:
    scan = reported(client, db, store, user)
    identify(client, scan)
    edit(client, scan, sentence, index=1)
    assert send_approval(client, scan) == {"approved": True, "warnings": []}
    assert warning_events(db) == []


def test_a_contradiction_that_was_edited_away_asks_nothing(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = reported(client, db, store, user)
    identify(client, scan)
    edit(client, scan, "This is a meningioma.", confirm=True)
    assert send_approval(client, scan)["approved"] is False
    edit(client, scan, "The outline is smooth.")
    assert send_approval(client, scan)["approved"] is True
    final = client.get(f"/scans/{scan.id}/report/trail").json()["final"]
    assert [w["choice"] for w in final["approval_warnings"]] == ["No answer"]


def test_warnings_are_exported_counted_and_deleted(
    client: TestClient, db: Session, store: FileStore, user: User
) -> None:
    scan = reported(client, db, store, user)
    identify(client, scan)
    edit(client, scan, "This is a meningioma.", confirm=True)
    send_approval(client, scan, confirm=True)
    assert review_counts(db)["warnings before approving, then approved"] == 1
    exported = client.post("/auth/me/export", json={"password": PASSWORD})
    archive = ZipFile(BytesIO(exported.content))
    name = next(n for n in archive.namelist() if n.endswith("report_review.json"))
    (row,) = json.loads(archive.read(name))["warnings_before_approving"]
    assert row["choice"] == "approved" and "meningioma" in row["warnings"][0]
    assert client.delete(f"/scans/{scan.id}").status_code == 204
    assert db.scalar(text("SELECT count(*) FROM report_approval_warnings")) == 0


def test_the_summary_counts_reports_to_review_and_approved(
    client: TestClient, make_api: ApiFactory, db: Session, store: FileStore, user: User
) -> None:  # D231
    def counts() -> tuple[int, int]:
        body = client.get("/scans/summary?since=2026-01-01T00:00:00Z").json()
        return body["to_review"], body["approved"]

    finished_scan(db, store, user)  # no report
    assert counts() == (0, 0)
    asked = finished_scan(db, store, user)
    assert client.post(f"/scans/{asked.id}/report").status_code == 202  # not written yet
    assert counts() == (0, 0)
    scan, second = reported(client, db, store, user), reported(client, db, store, user)
    assert counts() == (2, 0)
    identify(client, scan)
    assert approve(client, scan).status_code == 200
    assert counts() == (1, 1)
    identify(client, scan, **PATIENT, age=45)  # ends the approval, whose row stays
    assert counts() == (2, 0)
    assert approve(client, scan).status_code == 200  # a second row for the same report
    assert counts() == (1, 1)

    other = make_api(storage_dir=store.root)
    sign_in(other, db, "other@example.com")
    theirs = other.get("/scans/summary?since=2026-01-01T00:00:00Z").json()
    assert (theirs["to_review"], theirs["approved"]) == (0, 0)
    assert client.delete(f"/scans/{second.id}").status_code == 204
    assert counts() == (0, 1)

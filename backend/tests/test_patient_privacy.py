"""No AI step ever gets the patient details (D207, SECURITY.md section 13).

A scan with made-up details goes the whole way through the worker, once as a 2D image and once as
a 3D study, with stand-ins for the models. What the image models, the language model and the
checker are given is recorded, and so are the stored results, the logs, the audit log and every
database statement of the worker. None of them may hold a value, and the worker may not even ask
for the table.
"""

import json
import logging
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session

from app.inference.contract import FactsCard
from app.inference.registry import REAL_3D_ANALYZER
from app.models import Analysis, ReportRecord, Scan, ScanStatus, StoredFile
from app.reports.contract import SentenceCheck
from app.reports.interfaces import MaskFile
from app.reports.mock import MockReportChecker
from app.services.storage import FileStore
from app.worker.process import process_scan
from app.worker.report_job import process_report
from tests import synthetic
from tests.conftest import ApiFactory
from tests.fake_two_d import FakeTwoD
from tests.helpers import OCTET, audit_events, upload_study
from tests.test_llm_writer import FakeModel, reply
from tests.test_llm_writer import writer as llm_writer
from tests.test_reports_api import MASTER, queued, sign_in
from tests.test_worker import FakeThreeD

DETAILS = {
    "name": "Zyxwv Testpatient",
    "patient_id": "ZQ-774411",
    "age": 113,
    "sex": "other",
    "referring_doctor": "Dr. Qqexample",
    "indication": "Zzindication, made up",
    "exam_date": "1987-06-05",
}
# The age is looked for only where no random id can hold the same digits.
VALUES = ("Zyxwv", "Testpatient", "ZQ-774411", "Qqexample", "Zzindication", "1987-06-05")


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


@pytest.fixture
def statements(engine: Engine) -> Iterator[list[str]]:
    """Every SQL statement with its values, in order."""
    seen: list[str] = []

    def note(_conn: object, _cur: object, statement: str, values: object, *_: object) -> None:
        seen.append(f"{statement} {values!r}")

    event.listen(engine, "before_cursor_execute", note)
    yield seen
    event.remove(engine, "before_cursor_execute", note)


class RecordingChecker(MockReportChecker):
    def __init__(self) -> None:
        self.given: list[str] = []

    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        self.given += [*sentences, facts.model_dump_json()]
        return super().check_sentences(sentences, facts, mask)


def assert_none_in(where: str, content: object, values: Sequence[str] = VALUES) -> None:
    text = content.decode("latin-1") if isinstance(content, bytes) else str(content)
    assert [value for value in values if value in text] == [], where


@pytest.mark.parametrize("study", [False, True], ids=["2d", "3d"])
def test_the_ai_never_gets_the_patient_details(
    client: TestClient,
    db: Session,
    store: FileStore,
    statements: list[str],
    caplog: pytest.LogCaptureFixture,
    study: bool,
) -> None:
    caplog.set_level(logging.DEBUG)
    sign_in(client, db)
    if study:
        scan_id = upload_study(client, *synthetic.study_niftis())
    else:
        uploaded = client.post("/scans", content=synthetic.png(), headers=OCTET)
        assert uploaded.status_code == 202, uploaded.text
        scan_id = uploaded.json()["scan_id"]
    saved = client.put(f"/scans/{scan_id}/patient-details", json=DETAILS)
    assert saved.status_code == 200, saved.text
    assert any("patient_details" in s for s in statements)  # the recording works
    [scan] = db.scalars(select(Scan))

    # The image models.
    statements.clear()
    two_d, three_d = FakeTwoD(), FakeThreeD()
    process_scan(db, store, scan.id, analyzer=REAL_3D_ANALYZER, two_d=two_d, three_d=three_d)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    worker_statements = list(statements)
    given = three_d.volumes if study else two_d.pictures
    assert len(given) == 1
    for volumes in three_d.volumes:
        assert_none_in("the volumes", volumes.t1c + volumes.t2)
    for picture in two_d.pictures:
        assert_none_in("the picture", picture.tobytes())
    analysis = db.scalars(select(Analysis)).one()
    assert_none_in("the facts card", json.dumps(analysis.facts))
    assert_none_in("the model details", json.dumps(analysis.model_details))

    # The language model and the checker.
    report_id = queued(client, db, scan)
    statements.clear()
    model = FakeModel(reply(["A tumor is seen in the right occipital lobe."], ["Glioma."]))
    checker = RecordingChecker()
    process_report(db, store, report_id, writer=llm_writer(model), checker=checker)
    worker_statements += statements
    assert len(model.calls) == 1 and checker.given
    assert_none_in("the language model's request", model.calls, (*VALUES, "113"))
    assert_none_in("what the checker got", checker.given)

    # The worker neither reads the table nor holds a value in any statement.
    assert worker_statements
    assert [s for s in worker_statements if "patient_details" in s] == []
    assert_none_in("the worker's statements", worker_statements)

    # What is stored: the report with the raw draft, and every other file of the scan.
    record = db.scalars(select(ReportRecord)).one()
    report_file = db.get(StoredFile, record.file_id)
    assert report_file is not None
    stored = store.read_all(report_file, max_bytes=10**7)
    assert b"raw_draft" in stored and b"occipital" in stored
    for file in db.scalars(select(StoredFile)):
        assert_none_in(f"the stored {file.kind}", store.read_all(file, max_bytes=10**8))

    # Only the page puts them together, at the very end.
    page = client.get(f"/scans/{scan.id}/report")
    assert page.status_code == 200 and "Zyxwv Testpatient" in page.text
    assert client.get(f"/scans/{scan.id}/report/pdf").status_code == 200
    assert_none_in("the logs", caplog.text)
    assert_none_in("the audit log", [(e.event_type, e.details) for e in audit_events(db)])


def test_a_failed_step_does_not_log_them(
    client: TestClient, db: Session, store: FileStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    sign_in(client, db)
    uploaded = client.post("/scans", content=synthetic.png(), headers=OCTET)
    scan_id = uploaded.json()["scan_id"]
    assert client.put(f"/scans/{scan_id}/patient-details", json=DETAILS).status_code == 200
    [scan] = db.scalars(select(Scan))
    process_scan(db, store, scan.id)  # no models: the scan fails
    db.refresh(scan)
    assert scan.status is ScanStatus.FAILED
    assert_none_in("the logs", caplog.text)
    assert_none_in("the audit log", [(e.event_type, e.details) for e in audit_events(db)])

"""Write two sample report PDFs from made-up results, to look at without a scan or a database.

    uv run python -m tests.make_report_samples <folder>

`report-sample.pdf` is what the mock writer and checker make of an uncertain result with the
deliberate wrong side (D109). `report-sample-long.pdf` is a hand-written text over several pages.
"""

import sys
import uuid
from datetime import UTC, date, datetime, tzinfo
from pathlib import Path

from app.core.time import utcnow
from app.inference.contract import FactsCard, Hemisphere
from app.models import Analysis, InputType, ReportRecord, ReportStatus, Scan, T2State
from app.reports.build import build_report
from app.reports.contract import Report, StoredReport
from app.reports.mock import MockReportChecker, MockReportWriter
from app.reports.pdf import render_pdf
from app.schemas.patient_details import PatientDetails
from app.schemas.reports import ReportOut, report_out
from app.services.reports import OpenedReport
from tests.test_reports import cards_with_sides, unused_mask

SCAN_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def opened(
    facts: FactsCard,
    content: StoredReport,
    *,
    orientation_missing: bool = False,
    study_3d: bool = False,
    study_t2: T2State | None = None,
    at: datetime | None = None,
    zone: tzinfo = UTC,
    presence: str | None = None,
    patient: PatientDetails | None = None,
) -> ReportOut:
    now = at or utcnow()
    scan = Scan(
        id=SCAN_ID,
        input_type=facts.input_type or InputType.VOLUME_3D,
        orientation_missing=orientation_missing,
        study_3d=study_3d or study_t2 is not None,
        study_t2=study_t2,
    )
    analysis = Analysis(
        scan_id=SCAN_ID,
        facts=facts.model_dump(mode="json"),
        model_name="mock-1",
        created_at=now,
        model_details={"files": [], "presence": {"result": presence}} if presence else None,
    )
    record = ReportRecord(status=ReportStatus.DONE, created_at=now, finished_at=now)
    return report_out(OpenedReport(scan, analysis, record, content, patient), zone)


# Made up, as everything here (CLAUDE.md: never real patient data).
SAMPLE_PATIENT = PatientDetails(
    name="Test Patient 001",
    patient_id="TEST-0001",
    age=45,
    sex="female",
    referring_doctor="Dr. Example",
    indication="Made-up headache for three weeks.",
    exam_date=date(2026, 12, 20),
)


def mock_report(facts: FactsCard) -> StoredReport:
    return build_report(MockReportWriter(), MockReportChecker(), facts, unused_mask())


def checked(facts: FactsCard, report: Report) -> StoredReport:
    checks = MockReportChecker().check(report, facts, unused_mask())
    return StoredReport(
        report=report, checks=checks, checker=MockReportChecker.name, test_fault=False
    )


def uncertain_fault_card() -> FactsCard:
    return next(
        c
        for c in cards_with_sides()
        if c.tumor_type and c.tumor_type.uncertain and MockReportWriter().write(c).test_fault
    )


def long_report(facts: FactsCard) -> StoredReport:
    side = "left" if facts.hemisphere is Hemisphere.LEFT else "right"
    findings = [
        f"Made-up sentence {n}: the tumor is in the {side} hemisphere, its outline is "
        "smooth, and this text is long enough to need a second line on the page."
        for n in range(1, 25)
    ]
    findings += ["There is no extension into the insula."]
    findings += ["The outlined volume is 99 ml.", "Diameter ≥ 3 cm, with <b>markup</b> & signs."]
    return checked(
        facts,
        Report(
            findings=findings,
            impression=["Review by a qualified specialist is required."],
            sources=["sample-guideline.md#chunk-12", "sample-atlas.md#chunk-3"],
            model=MockReportWriter.name,
        ),
    )


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    facts = uncertain_fault_card()
    for name, content in (
        ("report-sample.pdf", mock_report(facts)),
        ("report-sample-long.pdf", long_report(facts)),
    ):
        report = opened(facts, content, study_t2=T2State.PRESENT, patient=SAMPLE_PATIENT)
        (folder / name).write_bytes(render_pdf(report, scan_id=SCAN_ID))
        print(folder / name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))

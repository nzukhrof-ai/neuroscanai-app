"""Response bodies for reports. Everything a page or a PDF must say next to a report is decided
here, so both say the same."""

from datetime import UTC, datetime, tzinfo

from pydantic import BaseModel

from app.core.local_time import moment_text
from app.inference.contract import FactsCard, Hemisphere
from app.inference.registry import is_mock
from app.models import InputType, ReportStatus, Scan
from app.reports.contract import (
    Checks,
    Report,
    SentenceCheck,
    SentenceStatus,
    SourceDetail,
    StoredReport,
)
from app.reports.registry import checker_is_mock, writer_is_mock
from app.reports.wording import ShownCheck, shown_check
from app.schemas.scans import (
    DISCLAIMER,
    NO_T2_LOCATION_NOTICE,
    ORIENTATION_NOTICE,
    UNCERTAIN_NOTICE,
    ChecksDisagreeOut,
    checks_disagree,
    is_uncertain,
    stored_card,
    t2_warning,
    test_banner,
    uncertain_reason,
)
from app.services.reports import OpenedReport
from app.worker.report_job import ReportError

VERIFIED_NOTE = (
    "A green mark means the side, region, volume or size in the sentence matches the tumor "
    "outline. "
    "It does not mean that the finding, or the outline itself, is correct. "
    "A dash marks a sentence without a side, region, volume, size or midline crossing."
)
TEST_FAULT_NOTICE = (
    "The test model named the wrong side in this report on purpose, to show how a contradicted "
    "sentence looks. It is not a real error."
)
FALLBACK_NOTICE = (
    "The local language model could not write this report, so it was written with fixed sentences "
    "from the scan result. It has no background from the reference library."
)
BACKGROUND_TITLE = "Background from the reference library"
BACKGROUND_NOTE = (
    "General knowledge about this tumor type, not a finding about this scan. "
    "These sentences are not checked against the tumor outline."
)


def source_line(detail: SourceDetail) -> str:
    """The source under a background sentence (D165); the page writes the same words."""
    return f"Source: {detail.title}, {detail.year}, page {detail.page}."


CONTRADICTED_HINT = "Do not rely on the sentences marked red below."
EARLIER_CHECKER_NOTICE = "Checked by the earlier test checker."
IMAGE_2D_NOTICE = "This is a single 2D image, so location cannot be verified."
NO_CLINICAL_INFORMATION = "No clinical information was provided."
ERROR_MESSAGES: dict[str, str] = {
    ReportError.WRITING_FAILED: "The report could not be written. Try again.",
    ReportError.INVALID_REPORT: "The report did not pass its checks and was not kept. Try again.",
    ReportError.INTERRUPTED: "Writing the report stopped before it finished. Try again.",
}
GENERIC_ERROR = "The report could not be written. Try again."


class ModelOut(BaseModel):
    name: str
    mock: bool


class ReportRequestedOut(BaseModel):
    status: ReportStatus


class ShownChecks(BaseModel):
    """One entry per sentence, in the order of the report."""

    findings: list[ShownCheck]
    impression: list[ShownCheck]


class ReportOut(BaseModel):
    """`checks` is what the checker stored, `shown` what the page and the PDF write about it.
    `report`, `checks`, `shown`, `writer` and `checker` are null until the status is done."""

    status: ReportStatus
    error: str | None
    report: Report | None
    checks: Checks | None
    shown: ShownChecks | None
    writer: ModelOut | None
    checker: ModelOut | None
    checker_notice: str | None  # a report checked before the real checker (D203)
    contradicted: str | None
    test_fault: str | None
    fallback: str | None
    analyzer: ModelOut
    test_model: str | None
    test_banner: str | None  # while the checker is a stand-in
    clinical_information: list[str]
    t2_warning: str | None  # a 3D study with an empty T2, or without one (D184)
    location_warning: str | None
    uncertain: str | None
    uncertain_reason: str | None  # when it is not a low confidence (D187)
    checks_disagree: ChecksDisagreeOut | None  # the headline of the report when set (D191)
    verified_note: str = VERIFIED_NOTE
    background_title: str = BACKGROUND_TITLE
    background_note: str = BACKGROUND_NOTE
    disclaimer: str = DISCLAIMER
    created_at: datetime
    finished_at: datetime | None


def _clinical_information(
    input_type: InputType | None, analysed_at: datetime, zone: tzinfo
) -> list[str]:
    kind = "2D image" if input_type is InputType.IMAGE_2D else "3D scan"
    return [
        NO_CLINICAL_INFORMATION,
        f"Scan type: {kind}.",
        f"Analysed on {moment_text(analysed_at, zone)}.",
    ]


def _location_warning(facts: FactsCard | None, scan: Scan) -> str | None:
    """Why the report names no side or region. Only a matter when there is a tumor."""
    if facts is None or not facts.tumor_present:
        return None
    if facts.input_type is InputType.IMAGE_2D:
        return IMAGE_2D_NOTICE
    if scan.orientation_missing:
        return ORIENTATION_NOTICE
    # A result from before D184 may still name a side; then this would not be true.
    if t2_warning(scan) and facts.hemisphere is Hemisphere.CANNOT_VERIFY:
        return NO_T2_LOCATION_NOTICE
    return None


def _test_model_notice(parts: list[tuple[str, ModelOut | None]]) -> str | None:
    """The parts of the content that a test model made, without its name (owner's rule); null when
    there are none. The simulated check has its own banner (test_banner)."""
    mocks = [part for part, model in parts if model and model.mock]
    if not mocks:
        return None
    return f"Made with a test model: {', '.join(mocks)}. It has no medical meaning."


def _shown(content: StoredReport) -> ShownChecks:
    def words(sentences: list[str], checks: list[SentenceCheck]) -> list[ShownCheck]:
        return [shown_check(s, c) for s, c in zip(sentences, checks, strict=True)]

    report, checks = content.report, content.checks
    return ShownChecks(
        findings=words(report.findings, checks.findings),
        impression=words(report.impression, checks.impression),
    )


def _contradicted_warning(checks: Checks) -> str | None:
    statuses = [check.status for check in (*checks.findings, *checks.impression)]
    wrong = statuses.count(SentenceStatus.CONTRADICTED)
    if wrong == 0:
        return None
    subject = (
        "1 sentence in this report is" if wrong == 1 else f"{wrong} sentences in this report are"
    )
    return f"{subject} contradicted by the tumor outline"


def report_out(opened: OpenedReport, zone: tzinfo = UTC) -> ReportOut:
    """`zone`: the reader's time zone, for the dates written in words (D190)."""
    scan, analysis, record = opened.scan, opened.analysis, opened.record
    facts = stored_card(analysis.facts)
    code = record.error_code
    out = ReportOut(
        status=record.status,
        error=None if code is None else ERROR_MESSAGES.get(code, GENERIC_ERROR),
        report=None,
        checks=None,
        shown=None,
        writer=None,
        checker=None,
        checker_notice=None,
        contradicted=None,
        test_fault=None,
        fallback=None,
        analyzer=ModelOut(name=analysis.model_name, mock=is_mock(analysis.model_name)),
        test_model=None,
        test_banner=test_banner(opened.content.checker if opened.content else None),
        clinical_information=_clinical_information(scan.input_type, analysis.created_at, zone),
        t2_warning=t2_warning(scan),
        location_warning=_location_warning(facts, scan),
        uncertain=UNCERTAIN_NOTICE if is_uncertain(facts) else None,
        uncertain_reason=uncertain_reason(analysis) if is_uncertain(facts) else None,
        checks_disagree=checks_disagree(analysis),
        created_at=record.created_at,
        finished_at=record.finished_at,
    )
    if content := opened.content:
        writer = content.report.model
        out.report = content.report
        out.checks = content.checks
        out.writer = ModelOut(name=writer, mock=writer_is_mock(writer))
        out.checker = ModelOut(name=content.checker, mock=checker_is_mock(content.checker))
        out.shown = _shown(content)
        if out.checker.mock:
            out.checker_notice = EARLIER_CHECKER_NOTICE
        out.contradicted = _contradicted_warning(content.checks)
        out.test_fault = TEST_FAULT_NOTICE if content.test_fault else None
        out.fallback = FALLBACK_NOTICE if content.fallback else None
    out.test_model = _test_model_notice(
        [
            ("result", out.analyzer),
            ("report text", None if out.fallback else out.writer),  # the fallback notice says it
        ]
    )
    return out

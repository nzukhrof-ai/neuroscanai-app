"""Response bodies for reports. Everything a page or a PDF must say next to a report is decided
here, so both say the same."""

from datetime import UTC, datetime, tzinfo

from pydantic import BaseModel

from app.core.local_time import moment_text
from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.inference.registry import is_mock
from app.models import InputType, ReportStatus, Scan
from app.reports.contract import (
    Checks,
    Report,
    SentenceCheck,
    SentenceStatus,
    StoredReport,
)
from app.reports.layout import ReportDocument, report_document
from app.reports.registry import checker_is_mock, writer_is_mock
from app.reports.review import (
    DRAFT_BANNER,
    NOT_REVIEWED,
    CurrentSentence,
    Review,
    Section,
    current_sentences,
)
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
    uncertain_type_line,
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
    "from the scan result."
)
CONTRADICTED_HINT = "Do not rely on the sentences marked red below."
EARLIER_CHECKER_NOTICE = "Checked by the earlier test checker."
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


class RemovedSentence(BaseModel):
    """A sentence the clinician took out; it can be put back."""

    section: Section
    index: int
    text: str


class ReviewOut(BaseModel):
    """What the clinician did with the report (D212, D213)."""

    status: str  # beside the title, on the page and in the PDF
    approved: bool
    changed: int  # sentences that no longer read as the AI wrote them
    can_review: bool  # may open the trail, edit and approve
    needs_patient_details: bool  # no name or no patient ID: it cannot be approved yet (D224)
    version: str  # sent back with an edit or an approval
    suggested_name: str | None  # the name on this user's last approval
    removed: list[RemovedSentence]


class ReportOut(BaseModel):
    """`checks` is what the checker stored, `shown` what the page and the PDF write about it.
    Both, like `report`, are the AI's own text; `document` is the report as shown, with the
    clinician's edits (D212). `report`, `checks`, `shown`, `document`, `review`,
    `writer` and `checker` are null until the status is done."""

    status: ReportStatus
    # While it is processing: "writing" or "checking" (D218); null otherwise.
    step: str | None = None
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
    draft_banner: str | None  # until the report is approved (D246)
    test_banner: str | None  # while the checker is a stand-in
    document: ReportDocument | None  # the sections as shown (app/reports/layout.py)
    review: ReviewOut | None
    type_line: str | None  # best guess and runner-up of an uncertain result (D215)
    t2_warning: str | None  # a 3D study with an empty T2, or without one (D184)
    uncertain: str | None
    uncertain_reason: str | None  # when it is not a low confidence (D187)
    checks_disagree: ChecksDisagreeOut | None  # the headline of the report when set (D191)
    verified_note: str = VERIFIED_NOTE
    disclaimer: str = DISCLAIMER
    created_at: datetime
    finished_at: datetime | None


def _location_reason(facts: FactsCard | None, scan: Scan) -> str | None:
    """Why a 3D report names no side or region, for its limitations. Only a matter when there is a
    tumor. A 2D image has its own line there."""
    if facts is None or not facts.tumor_present or facts.input_type is InputType.IMAGE_2D:
        return None
    if scan.orientation_missing:
        return ORIENTATION_NOTICE
    # A result from before D184 may still name a side; then this would not be true.
    if t2_warning(scan) and facts.hemisphere is Hemisphere.CANNOT_VERIFY:
        return NO_T2_LOCATION_NOTICE
    return None


def type_assessed(facts: FactsCard | None, disagree: ChecksDisagreeOut | None) -> bool:
    """The report gives a tumor type: not without a tumor, not when the type could not be
    determined (D186), and not when the checks disagree (D191)."""
    if facts is None or not facts.tumor_present or facts.tumor_type is None or disagree:
        return False
    return facts.tumor_type.label is not TumorLabel.CANNOT_DETERMINE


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


def review_status(review: Review, zone: tzinfo) -> str:
    if review.approval is None:
        return NOT_REVIEWED
    at = moment_text(review.approval.at, zone)
    return f"Reviewed and approved by {review.approval.name} on {at}"


def _review_out(
    review: Review, sentences: list[CurrentSentence], zone: tzinfo, *, identified: bool
) -> ReviewOut:
    return ReviewOut(
        status=review_status(review, zone),
        approved=review.approval is not None,
        changed=sum(s.changed for s in sentences),
        can_review=review.can_review,
        needs_patient_details=not identified,
        version=review.version,
        suggested_name=review.suggested_name,
        removed=[
            RemovedSentence(section=s.section, index=s.index, text=s.original)
            for s in sentences
            if s.text is None
        ],
    )


def _contradicted_warning(sentences: list[CurrentSentence]) -> str | None:
    statuses = [s.check.status for s in sentences if s.check is not None]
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
        step=record.progress_step if record.status is ReportStatus.PROCESSING else None,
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
        draft_banner=None,
        test_banner=test_banner(opened.content.checker if opened.content else None),
        document=None,
        review=None,
        type_line=uncertain_type_line(analysis),
        t2_warning=t2_warning(scan),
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
        sentences = current_sentences(content, opened.review.edits)
        out.review = _review_out(
            opened.review,
            sentences,
            zone,
            identified=opened.patient is not None and opened.patient.identifies_patient(),
        )
        out.draft_banner = None if out.review.approved else DRAFT_BANNER
        out.document = report_document(
            scan,
            sentences=sentences,
            location_reason=_location_reason(facts, scan),
            finished_at=record.finished_at,
            zone=zone,
            patient=opened.patient,
            patient_unreadable=opened.patient_unreadable,
            approved=out.review.approved,
            wording=opened.review.wording,
            type_assessed=type_assessed(facts, out.checks_disagree),
            tumor_present=facts is None or facts.tumor_present is not False,
        )
        if out.checker.mock:
            out.checker_notice = EARLIER_CHECKER_NOTICE
        out.contradicted = _contradicted_warning(sentences)
        out.test_fault = TEST_FAULT_NOTICE if content.test_fault else None
        out.fallback = FALLBACK_NOTICE if content.fallback else None
    out.test_model = _test_model_notice(
        [
            ("result", out.analyzer),
            ("report text", None if out.fallback else out.writer),  # the fallback notice says it
        ]
    )
    return out

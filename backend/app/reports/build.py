"""Write a report, refuse it if it breaks a rule that does not depend on the writer, check it."""

from app.inference.contract import FactsCard, Hemisphere
from app.reports.claims import names_location, names_place_word
from app.reports.contract import StoredReport
from app.reports.interfaces import MaskFile, ReportChecker, ReportWriter, WrittenReport
from app.reports.mock import MockReportWriter, disagree_report


class InvalidReportError(ValueError):
    """The writer's or the checker's output breaks the rules; nothing of it is kept."""


def build_report(
    writer: ReportWriter,
    checker: ReportChecker,
    facts: FactsCard,
    mask: MaskFile | None,
    *,
    checks_disagree: bool = False,
) -> StoredReport:
    """`checks_disagree`: the facts card cannot say it, so the writer is not asked and the report
    is the fixed sentences of D191. No language model can state a type or a confidence then."""
    if checks_disagree:
        written = WrittenReport(disagree_report(facts, writer.name))
    else:
        written = writer.write(facts)
    report = written.report
    # A fallback report is the fixed-sentence writer's and says so (D165).
    expected = MockReportWriter.name if written.fallback else writer.name
    if report.model != expected:
        raise InvalidReportError("the report names another model")
    if written.test_fault and (not writer.is_mock or written.fallback):
        raise InvalidReportError("only a mock may put a mistake in on purpose")
    if facts.hemisphere is Hemisphere.CANNOT_VERIFY and any(
        names_location(sentence) for sentence in report.sentences()
    ):
        raise InvalidReportError("a side or region was named, but location cannot be verified")
    # The writer drops such background sentences itself (D165); this refuses one that got through.
    if report.background and not facts.tumor_present:
        raise InvalidReportError("a report without a tumor has no background")
    if any(names_place_word(b.text) for b in report.background):
        raise InvalidReportError("a background sentence names a place")
    checks = checker.check(report, facts, mask)
    try:
        return StoredReport(
            report=report,
            checks=checks,
            checker=checker.name,
            test_fault=written.test_fault,
            fallback=written.fallback,
            writer_details=written.details,
        )
    except ValueError as exc:
        raise InvalidReportError("the checks do not fit the report") from exc

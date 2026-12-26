"""Write a report, refuse it if it breaks a rule that does not depend on the writer, check it."""

from collections.abc import Callable

from app.inference.contract import FactsCard, Hemisphere
from app.reports.claims import extract, names_location, names_place_word
from app.reports.contract import (
    MAX_SENTENCE,
    RawDraft,
    RawSentence,
    SentenceCheck,
    StoredReport,
)
from app.reports.interfaces import (
    MaskFile,
    ReportChecker,
    ReportWriter,
    WrittenReport,
    as_checks,
)
from app.reports.mock import MockReportWriter, disagree_report


class InvalidReportError(ValueError):
    """The writer's or the checker's output breaks the rules; nothing of it is kept."""


def _checkable(sentence: RawSentence) -> bool:
    """A raw sentence follows no rules, and one that cannot be read must not cost the report."""
    if sentence.section == "background" or len(sentence.text) > MAX_SENTENCE:
        return False
    try:
        extract(sentence.text)
    except ValueError:  # e.g. an impossible number
        return False
    return True


def _checked(raw: RawDraft, checks: list[SentenceCheck]) -> RawDraft:
    left = iter(checks)
    return raw.model_copy(
        update={
            "sentences": [
                s.model_copy(update={"check": next(left)}) if _checkable(s) else s
                for s in raw.sentences
            ]
        }
    )


def build_report(
    writer: ReportWriter,
    checker: ReportChecker,
    facts: FactsCard,
    mask: MaskFile | None,
    *,
    checks_disagree: bool = False,
    on_checking: Callable[[], None] = lambda: None,
) -> StoredReport:
    """`checks_disagree`: the facts card cannot say it, so the writer is not asked and the report
    is the fixed sentences of D191. No language model can state a type or a confidence then.
    `on_checking` is called when the text is ready and its claims are checked next."""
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
    # The raw draft is checked in the same go, so the outline is measured once (D200).
    raw = written.raw_draft
    checkable = [s.text for s in raw.sentences if _checkable(s)] if raw else []
    count = len(report.sentences())
    on_checking()
    found = checker.check_sentences([*report.sentences(), *checkable], facts, mask)
    if len(found) != count + len(checkable):
        raise InvalidReportError("every sentence needs exactly one check")
    try:
        return StoredReport(
            report=report,
            checks=as_checks(report, found[:count]),
            checker=checker.name,
            test_fault=written.test_fault,
            fallback=written.fallback,
            writer_details=written.details,
            raw_draft=_checked(raw, found[count:]) if raw else None,
            passages=list(written.passages),
        )
    except ValueError as exc:
        raise InvalidReportError("the checks do not fit the report") from exc

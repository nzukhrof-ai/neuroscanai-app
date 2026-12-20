"""Which writers and checkers exist. Phase 3 adds the real ones here and changes the defaults."""

from app.cgvm.checker import CgvmReportChecker
from app.reports.interfaces import ReportChecker, ReportWriter
from app.reports.mock import MockReportChecker, MockReportWriter

WRITERS: dict[str, type[ReportWriter]] = {MockReportWriter.name: MockReportWriter}
CHECKERS: dict[str, type[ReportChecker]] = {
    MockReportChecker.name: MockReportChecker,
    CgvmReportChecker.name: CgvmReportChecker,
}
DEFAULT_WRITER = MockReportWriter.name
# Still the mock: the real checker (D143) is switched on in a later step.
DEFAULT_CHECKER = MockReportChecker.name


def writer_is_mock(name: str) -> bool:
    """A name no longer listed counts as a mock, as for analyzers (D95)."""
    writer = WRITERS.get(name)
    return writer is None or writer.is_mock


def checker_is_mock(name: str) -> bool:
    checker = CHECKERS.get(name)
    return checker is None or checker.is_mock

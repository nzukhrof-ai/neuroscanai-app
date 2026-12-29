"""What a report writer and a report checker must implement: the LLM writer and CGVM, and mocks
in tests. Both run in the worker. The checker also runs in a web request, for one sentence that a
clinician edited (app/services/report_review.py)."""

from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from app.cgvm.placement import Placement
from app.inference.contract import FactsCard
from app.reports.contract import (
    Checks,
    FallbackReason,
    RawDraft,
    Report,
    RetrievedPassage,
    SentenceCheck,
    WriterDetails,
)


@dataclass(frozen=True)
class WrittenReport:
    report: Report
    # Set only by a mock that put a mistake into the report on purpose (D109).
    test_fault: bool = False
    # Set by the LLM writer when the fixed-sentence writer wrote the report instead (D165).
    fallback: FallbackReason | None = None
    details: WriterDetails | None = None
    # What the language model wrote before the app's rules, not yet checked (D200).
    raw_draft: RawDraft | None = None
    # What the writer was given from the reference library (D211).
    passages: tuple[RetrievedPassage, ...] = ()


class ReportWriter(ABC):
    # Also the report's "model" value.
    name: ClassVar[str]
    is_mock: ClassVar[bool] = False

    @abstractmethod
    def write(self, facts: FactsCard) -> WrittenReport:
        """The writer sees the facts card, nothing else from the scan (SECURITY.md section 13)."""

    def runtime(self) -> dict[str, Any]:
        """Where its models ran and their checksums (`device`, `files`), asked right after a report
        for the processing record (D221). Empty when there is no model or it cannot say."""
        return {}


@dataclass(frozen=True)
class MaskFile:
    """The segmentation mask of the result being checked.

    `path` is the file on disk, which is encrypted (D52): opening it directly gives no mask.
    `read()` returns the decrypted NIfTI (.nii.gz, on the image's grid, D72) in memory.
    Never write it to disk.
    `labels` says what its values mean: "binary" (0 and 1, the mock and older results, D72) or
    "dataset501" (0, 1 tumor core, 2 edema: the real 3D models, D178); see cgvm.mask_facts.Scheme.
    """

    path: Path
    read: Callable[[], bytes]
    labels: str = "binary"
    # The 3D study had no usable T2: the outline may be in the wrong place, so no side or region is
    # checked against it (D184).
    t2_unusable: bool = False
    # Where the scan lies on the brain atlas, when it had to be aligned to it (D240).
    placement: Placement | None = None
    # On the atlas grid by its header, but the brain is somewhere else, and it could not be aligned.
    misplaced: bool = False


class ReportChecker(ABC):
    name: ClassVar[str]
    is_mock: ClassVar[bool] = False

    @abstractmethod
    def check_sentences(
        self, sentences: Sequence[str], facts: FactsCard, mask: MaskFile | None
    ) -> list[SentenceCheck]:
        """One check per sentence, in order. `mask` is None when no outline is stored."""

    def check(self, report: Report, facts: FactsCard, mask: MaskFile | None) -> Checks:
        return as_checks(report, self.check_sentences(report.sentences(), facts, mask))


def as_checks(report: Report, checks: Sequence[SentenceCheck]) -> Checks:
    count = len(report.findings)
    return Checks(findings=list(checks[:count]), impression=list(checks[count:]))

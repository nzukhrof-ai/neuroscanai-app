"""The mock writer and the mock checker, used until Phase 3.

The writer fills fixed sentences from the facts card. A writer that is always right would never
show "Contradicted", so in about 1 in 4 scans with a left or right side it names the wrong side on
purpose, always for the same results, and says so (`test_fault`, D109).

The checker really compares sentences with the facts card; it is never told about the fault. It
takes the mask like the real one will, but does not open it.
"""

import hashlib
import math

from app.inference.contract import FactsCard, Hemisphere, TumorLabel
from app.models import InputType
from app.reports import claims
from app.reports.contract import Checks, Report, SentenceCheck, SentenceStatus
from app.reports.interfaces import MaskFile, ReportChecker, ReportWriter, WrittenReport

FAULT_ONE_IN = 4
_OPPOSITE = {Hemisphere.LEFT: Hemisphere.RIGHT, Hemisphere.RIGHT: Hemisphere.LEFT}
_PLACES = {
    Hemisphere.LEFT: "in the left hemisphere",
    Hemisphere.RIGHT: "in the right hemisphere",
    Hemisphere.BILATERAL: "in both hemispheres",
    Hemisphere.MIDLINE: "in the midline",
}
_TYPES = {
    TumorLabel.GLIOMA: "a glioma",
    TumorLabel.MENINGIOMA: "a meningioma",
    TumorLabel.PITUITARY: "a pituitary tumor",
}
SPECIALIST = "Review by a qualified specialist is required."
UNCERTAIN = "The result is uncertain."


def _has_fault(facts: FactsCard) -> bool:
    if facts.hemisphere not in _OPPOSITE:
        return False
    # Without the mask's random id, so the same result always gives the same report.
    content = facts.model_dump_json(exclude={"mask_file"})
    return hashlib.sha256(content.encode("utf-8")).digest()[0] % FAULT_ONE_IN == 0


def _percent(confidence: float) -> int:
    """Rounded down, like the results page: 69.9 % must not read as 70 %."""
    return math.floor(confidence * 100 + 1e-6)


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _volume(volume_ml: float) -> str:
    return "less than 0.1 ml" if volume_ml < 0.1 else f"{volume_ml:.1f} ml"


class MockReportWriter(ReportWriter):
    name = "mock-report-1"
    is_mock = True

    def write(self, facts: FactsCard) -> WrittenReport:
        kind = facts.tumor_type
        if kind is None:
            raise ValueError("no result to write about")
        confidence = f"model confidence {_percent(kind.confidence)}%"
        closing = [UNCERTAIN, SPECIALIST] if kind.uncertain else [SPECIALIST]
        if not facts.tumor_present:
            return self._report(
                [f"No tumor was found ({confidence})."], ["No tumor was found.", *closing]
            )

        fault = _has_fault(facts)
        findings, impression = [], [f"The result suggests {_TYPES[kind.label]}."]
        side = facts.hemisphere
        if side is None or side is Hemisphere.CANNOT_VERIFY:
            findings += [
                "A tumor is outlined in the scan.",
                "The side and region of the tumor cannot be verified for this scan.",
            ]
        else:
            named = _OPPOSITE[side] if fault else side
            findings.append(f"A tumor is outlined {_PLACES[named]}.")
            impression.append(f"The tumor is {_PLACES[side]}.")
        if facts.regions:
            findings.append(f"It involves the {_listed([r.value for r in facts.regions])}.")
        if facts.volume_ml is not None:
            findings.append(f"The outlined volume is {_volume(facts.volume_ml)}.")
        elif facts.input_type is InputType.IMAGE_2D:
            findings.append("The volume cannot be measured on a 2D image.")
        findings.append(f"The appearance suggests {_TYPES[kind.label]} ({confidence}).")
        return self._report(findings, [*impression, *closing], fault=fault)

    def _report(
        self, findings: list[str], impression: list[str], *, fault: bool = False
    ) -> WrittenReport:
        return WrittenReport(
            Report(findings=findings, impression=impression, sources=[], model=self.name), fault
        )


_SIDE_NAMES = {
    Hemisphere.LEFT: "left hemisphere",
    Hemisphere.RIGHT: "right hemisphere",
    Hemisphere.BILATERAL: "both hemispheres",
    Hemisphere.MIDLINE: "midline",
}
NO_TUMOR = "No tumor was outlined, so there is nothing to compare this sentence with."
NOTHING_TO_CHECK = "This sentence says nothing that the tumor outline can confirm."
NO_LOCATION = "The location cannot be verified for this scan."
NO_VOLUME = "The volume cannot be measured for this scan."
NEGATED = "This sentence says what is absent, which the tumor outline cannot confirm."
TYPE_UNCHECKED = "The tumor outline shows where the tumor is, not which type it is."


class MockReportChecker(ReportChecker):
    name = "mock-check-1"
    is_mock = True

    def check(self, report: Report, facts: FactsCard, mask: MaskFile | None) -> Checks:
        return Checks(
            findings=[self._check(s, facts) for s in report.findings],
            impression=[self._check(s, facts) for s in report.impression],
        )

    def _check(self, sentence: str, facts: FactsCard) -> SentenceCheck:
        """Contradicted if anything in it is wrong; verified only if everything in it that can be
        right or wrong was compared and matches."""
        if not facts.tumor_present:
            return SentenceCheck(status=SentenceStatus.CANNOT_VERIFY, evidence=NO_TUMOR)
        unknown: list[str] = []
        wrong: list[str] = []
        right: list[str] = []
        sides, regions = claims.sides_in(sentence), claims.regions_in(sentence)
        volumes = claims.volumes_in(sentence)
        if claims.is_negated(sentence) and (sides or regions or volumes):
            return SentenceCheck(status=SentenceStatus.CANNOT_VERIFY, evidence=NEGATED)

        if sides or regions:
            if facts.hemisphere in (None, Hemisphere.CANNOT_VERIFY):
                unknown.append(NO_LOCATION)
            else:
                if sides and facts.hemisphere is not None:
                    text = f"The tumor outline is in: {_SIDE_NAMES[facts.hemisphere]}."
                    (right if sides == {facts.hemisphere} else wrong).append(text)
                if regions and not facts.regions:
                    unknown.append("No region was reported for this tumor.")
                elif regions and facts.regions:
                    text = f"Regions of the tumor outline: {_listed(list(facts.regions))}."
                    (right if regions <= set(facts.regions) else wrong).append(text)
        if volumes:
            if facts.volume_ml is None:
                unknown.append(NO_VOLUME)
            else:
                allowed = max(0.1, 0.05 * facts.volume_ml) + 1e-9
                close = all(abs(v - facts.volume_ml) <= allowed for v in volumes)
                text = f"The tumor outline measures {_volume(facts.volume_ml)}."
                (right if close else wrong).append(text)
        if claims.names_tumor_type(sentence):
            unknown.append(TYPE_UNCHECKED)

        if wrong:
            return SentenceCheck(status=SentenceStatus.CONTRADICTED, evidence=" ".join(wrong))
        if unknown or not right:
            evidence = " ".join([*unknown, *right]) or NOTHING_TO_CHECK
            return SentenceCheck(status=SentenceStatus.CANNOT_VERIFY, evidence=evidence)
        return SentenceCheck(status=SentenceStatus.VERIFIED, evidence=" ".join(right))

"""The real checker (CGVM, D143 to D145). Synthetic masks only, on the small made-up atlas of
test_cgvm_mask_facts (60 x 60 x 40 at 1 mm, RAS+, midline plane at x = 29.5; frontal lobe y >= 30,
parietal lobe y < 30, corpus callosum x 27..32, y 20..40, z 25..30).

The standard tumor is a 10 mm cube in the left frontal lobe: x 10..19, y 40..49, z 10..19, 1.0 mL;
11 mm from the parietal lobe and from the right frontal lobe, 10.5 mm from the midline plane;
largest axial diameter 12.7 mm, 3D diameter 15.6 mm.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest

from app.cgvm.checker import (
    IMAGE_2D,
    IMAGE_2D_MEASURE,
    NO_ORIENTATION,
    NO_T2,
    NOT_ON_ATLAS,
    UNREADABLE,
    CgvmReportChecker,
    read_mask,
)
from app.inference.contract import FactsCard, TumorLabel
from app.models import InputType
from app.reports import registry
from app.reports.contract import (
    Checks,
    ClaimType,
    Report,
    SentenceCheck,
    SentenceStatus,
    StoredReport,
)
from app.reports.interfaces import MaskFile
from app.reports.mock import NO_TUMOR, TYPE_UNCHECKED
from app.worker.parsing.volume import nifti_gz
from tests.test_cgvm_mask_facts import ATLAS, SHAPE, box
from tests.test_reports import card

V = SentenceStatus.VERIFIED
C = SentenceStatus.CONTRADICTED
CV = SentenceStatus.CANNOT_VERIFY
NONE = SentenceStatus.NO_LOCATION_CLAIM


def blank(shape: tuple[int, int, int] = SHAPE) -> npt.NDArray[np.int16]:
    return np.zeros(shape, dtype=np.int16)


def left_frontal() -> npt.NDArray[np.int16]:
    return box(blank(), (10, 19), (40, 49), (10, 19))


def mask_file(mask: npt.NDArray[np.int16], *, orientation_known: bool = True) -> MaskFile:
    data = nifti_gz(mask.astype(np.uint8), np.eye(4), orientation_known=orientation_known)
    return MaskFile(path=Path("mask.enc"), read=lambda: data)


def check(
    sentence: str,
    mask: npt.NDArray[np.int16] | MaskFile | None,
    facts: FactsCard | None = None,
) -> SentenceCheck:
    report = Report(findings=[sentence], impression=["Review is required."], sources=[], model="m")
    file = mask_file(mask) if isinstance(mask, np.ndarray) else mask
    return CgvmReportChecker(atlas=ATLAS).check(report, facts or card(), file).findings[0]


def status(sentence: str, mask: npt.NDArray[np.int16] | MaskFile | None) -> SentenceStatus:
    return check(sentence, mask).status


# ------------------------------------------------------------------ location: regions (rule 1)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The tumor involves the left frontal lobe.", V),
        ("The frontal lobe is involved.", V),
        ("The tumor involves the right frontal lobe.", C),
        ("The tumor involves the parietal lobe.", C),
        ("There is no involvement of the parietal lobe.", V),
        ("There is no involvement of the right frontal lobe.", V),
        ("There is no involvement of the left frontal lobe.", C),
        ("The mass involves both frontal lobes.", C),
    ],
)
def test_region_claims_against_a_left_frontal_tumor(
    sentence: str, expected: SentenceStatus
) -> None:
    assert status(sentence, left_frontal()) is expected


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("Possible involvement of the left frontal lobe.", V),
        ("Possible involvement of the right frontal lobe.", C),
        ("The parietal lobe may be involved.", C),
    ],
)
def test_hedged_claims_are_judged_like_definite_ones(
    sentence: str, expected: SentenceStatus
) -> None:
    found = check(sentence, left_frontal())
    assert found.status is expected
    assert found.claims[0].certainty.value == "hedged"


def test_an_uncertain_region_cannot_be_verified_either_way() -> None:
    # Wholly frontal, but 1 mm from the parietal lobe: parietal is uncertain.
    near = box(blank(), (10, 19), (30, 39), (10, 19))
    assert status("The tumor involves the parietal lobe.", near) is CV
    assert status("The parietal lobe is spared.", near) is CV


def test_a_region_side_is_judged_on_that_side_not_on_the_side_fact() -> None:
    both = box(blank(), (20, 39), (40, 49), (10, 19))  # 1 mL each side: bilateral
    assert status("The tumor involves the left frontal lobe.", both) is V
    assert status("The tumor involves the right frontal lobe.", both) is V
    assert status("The mass involves both frontal lobes.", both) is V


# ------------------------------------------------------------ location: side alone (rules 2, 3)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("A left-sided mass is seen.", V),
        ("The lesion is in the right hemisphere.", C),
        ("A bilateral mass is seen.", C),
        ("A midline mass is seen.", C),
        ("There is no extension into the right hemisphere.", V),
        ("There is no extension into the left hemisphere.", C),
    ],
)
def test_side_claims_against_a_left_tumor(sentence: str, expected: SentenceStatus) -> None:
    assert status(sentence, left_frontal()) is expected


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("A bilateral mass is seen.", V),
        ("A left-sided mass is seen.", C),
        ("The lesion is in the right hemisphere.", C),
        ("A midline mass is seen.", CV),
        ("There is no extension into the right hemisphere.", C),
    ],
)
def test_side_claims_against_a_bilateral_tumor(sentence: str, expected: SentenceStatus) -> None:
    both = box(blank(), (20, 39), (40, 49), (10, 19))
    assert status(sentence, both) is expected


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("A midline mass is seen.", V),
        ("A left-sided mass is seen.", CV),
        ("A bilateral mass is seen.", CV),
    ],
)
def test_side_claims_against_a_midline_tumor(sentence: str, expected: SentenceStatus) -> None:
    callosum = box(blank(), (27, 32), (20, 40), (25, 30))
    assert status(sentence, callosum) is expected


def test_a_side_fact_that_cannot_be_decided_verifies_nothing() -> None:
    # 89% left, 0.2 mL right: neither one side nor bilateral.
    leaning = box(blank(), (14, 31), (40, 49), (10, 19))
    assert status("A left-sided mass is seen.", leaning) is CV
    assert status("A bilateral mass is seen.", leaning) is CV


def test_a_denied_hemisphere_close_to_the_plane_cannot_be_verified() -> None:
    # Nothing on the right, but only 1.5 mm from the plane.
    close = box(blank(), (10, 28), (40, 49), (10, 19))
    found = check("There is no extension into the right hemisphere.", close)
    assert found.status is CV
    evidence = found.claims[0].evidence
    assert evidence is not None and evidence.sides is not None
    assert evidence.sides.named_zone == "uncertain"
    assert evidence.sides.distance_to_plane_mm == pytest.approx(1.5)


# ------------------------------------------------------------------ volume, size, crossing


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The volume is 1 ml.", V),
        ("The volume is 2 ml.", V),  # 1 mL tolerance is larger than 10% of 1 mL
        ("The volume is 2.5 ml.", C),
        ("The volume is not 5 ml.", CV),
    ],
)
def test_volume_with_the_one_ml_floor(sentence: str, expected: SentenceStatus) -> None:
    assert status(sentence, left_frontal()) is expected


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The volume is 25 ml.", V),
        ("The volume is 20.8 ml.", V),
        ("The volume is 26 ml.", C),
        ("The volume is 20.5 ml.", C),
    ],
)
def test_volume_with_the_ten_percent_tolerance(sentence: str, expected: SentenceStatus) -> None:
    big = box(blank(), (3, 28), (31, 56), (3, 36))  # 22.984 mL: accepted 20.69 to 25.28 mL
    assert status(sentence, big) is expected


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The mass measures 10 mm.", V),
        ("The mass measures 8 mm.", V),  # axial 12.7 - 5
        ("The mass measures 20 mm.", V),  # 3D 15.6 + 5
        ("The mass measures 7 mm.", C),
        ("The mass measures 21 mm.", C),
    ],
)
def test_size_between_the_axial_and_3d_diameters(sentence: str, expected: SentenceStatus) -> None:
    assert status(sentence, left_frontal()) is expected


def test_size_evidence_keeps_both_diameters_and_the_accepted_range() -> None:
    evidence = check("The mass measures 10 mm.", left_frontal()).claims[0].evidence
    assert evidence is not None
    assert evidence.axial_diameter_mm == pytest.approx(np.sqrt(2) * 9)
    assert evidence.diameter_3d_mm == pytest.approx(np.sqrt(3) * 9)
    assert evidence.accepted_min_mm == pytest.approx(np.sqrt(2) * 9 - 5)
    assert evidence.accepted_max_mm == pytest.approx(np.sqrt(3) * 9 + 5)


@pytest.mark.parametrize(
    ("mask", "crosses", "does_not"),
    [
        (box(blank(), (10, 19), (40, 49), (10, 19)), C, V),  # crossing no
        (box(blank(), (20, 39), (40, 49), (10, 19)), V, C),  # crossing yes
        (box(blank(), (10, 28), (40, 49), (10, 19)), CV, CV),  # crossing uncertain
    ],
)
def test_midline_crossing(
    mask: npt.NDArray[np.int16], crosses: SentenceStatus, does_not: SentenceStatus
) -> None:
    assert status("The tumor crosses the midline.", mask) is crosses
    assert status("The tumor does not cross the midline.", mask) is does_not


# ------------------------------------------------------------------ orientation unknown (rule 5)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The tumor involves the left frontal lobe.", CV),
        ("A left-sided mass is seen.", CV),
        ("The tumor crosses the midline.", CV),
        ("The volume is 1 ml.", V),
        ("The volume is 4 ml.", C),
        ("The mass measures 10 mm.", CV),
        ("The mass measures 21 mm.", C),  # longer than any slice can be: 15.6 + 5
    ],
)
def test_a_mask_without_orientation(sentence: str, expected: SentenceStatus) -> None:
    found = check(sentence, mask_file(left_frontal(), orientation_known=False))
    assert found.status is expected
    if found.claims[0].type is ClaimType.LOCATION:
        assert found.evidence == NO_ORIENTATION


# ------------------------------------------------------------------ nothing to measure (rule 6)


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The tumor involves the left frontal lobe.", CV),
        ("A left-sided mass is seen.", CV),
        ("The tumor crosses the midline.", CV),
        ("The volume is 1 ml.", V),
        ("The volume is 4 ml.", C),
        ("The mass measures 10 mm.", V),
        ("The mass measures 40 mm.", C),
        ("The mass measures 2 mm.", C),
    ],
)
def test_off_the_atlas_grid_only_volume_and_size_are_checked(
    sentence: str, expected: SentenceStatus
) -> None:  # D199
    other = box(blank((50, 50, 40)), (10, 19), (30, 39), (10, 19))
    found = check(sentence, other)
    assert found.status is expected
    if expected is CV:
        assert found.evidence == NOT_ON_ATLAS


def test_a_tilted_mask_has_no_axial_diameter_but_a_volume() -> None:
    turn = np.eye(4)
    turn[:2, :2] = [[np.cos(0.2), -np.sin(0.2)], [np.sin(0.2), np.cos(0.2)]]
    data = nifti_gz(left_frontal().astype(np.uint8), turn, orientation_known=True)
    file = MaskFile(path=Path("m"), read=lambda: data)
    assert status("The volume is 1 ml.", file) is V
    assert status("The mass measures 10 mm.", file) is CV
    assert status("A left-sided mass is seen.", file) is CV


@pytest.mark.parametrize(
    ("sentence", "expected"),
    [
        ("The tumor involves the left frontal lobe.", CV),
        ("A left-sided mass is seen.", CV),
        ("The tumor does not cross the midline.", CV),
        ("The volume is 1 ml.", V),
        ("The mass measures 10 mm.", V),
    ],
)
def test_without_a_usable_t2_no_place_is_checked(sentence: str, expected: SentenceStatus) -> None:
    found = check(sentence, replace(mask_file(left_frontal()), t2_unusable=True))  # D184, D199
    assert found.status is expected
    if expected is CV:
        assert found.evidence == NO_T2


@pytest.mark.parametrize(
    "data",
    [
        b"not a nifti file",
        b"\x1f\x8b broken gzip",
        nifti_gz(np.full((4, 4, 4), 0.5, dtype=np.float32), np.eye(4), orientation_known=True),
    ],
)
def test_an_unreadable_mask_cannot_verify_anything(data: bytes) -> None:
    found = check("The volume is 1 ml.", MaskFile(path=Path("m"), read=lambda: data))
    assert (found.status, found.evidence) == (CV, UNREADABLE)


def test_a_label_outside_the_binary_scheme_is_not_measured() -> None:
    found = check("The volume is 1 ml.", box(left_frontal(), (30, 35), (40, 45), (10, 15), 2))
    assert (found.status, found.evidence) == (CV, UNREADABLE)


def test_the_3d_models_mask_is_measured_on_its_tumor_core() -> None:
    """The real 3D models' masks hold 1 tumor core and 2 edema (D178): the core is measured, as
    for the facts card; the same mask as a binary one is refused (label 2)."""
    core = box(blank(), (10, 20), (40, 49), (10, 19))  # 1.1 mL in the left frontal lobe
    voxels = box(core, (35, 45), (40, 49), (10, 19), 2)  # edema in the right frontal lobe
    data = nifti_gz(voxels.astype(np.uint8), np.eye(4), orientation_known=True)

    def labelled(labels: str) -> MaskFile:
        return MaskFile(path=Path("m"), read=lambda: data, labels=labels)

    assert check("The tumor involves the left frontal lobe.", labelled("dataset501")).status is V
    assert check("The tumor involves the right frontal lobe.", labelled("dataset501")).status is C
    found = check("The tumor involves the left frontal lobe.", labelled("binary"))
    assert (found.status, found.evidence) == (CV, UNREADABLE)


def test_a_core_under_one_ml_is_held_to_its_own_volume() -> None:  # D198
    """A 0.5 mL core in a 3 mL tumor: the place is judged on the whole tumor (D140), the volume on
    the core, because the report states the core volume."""
    whole = box(blank(), (10, 19), (35, 49), (10, 29), 2)
    voxels = box(whole, (10, 19), (40, 49), (10, 14), 1).astype(np.uint8)
    data = nifti_gz(voxels, np.eye(4), orientation_known=True)
    file = MaskFile(path=Path("m"), read=lambda: data, labels="dataset501")
    found = check("The tumor core volume is 0.5 ml.", file)
    evidence = found.claims[0].evidence
    assert found.status is V and evidence is not None
    assert (evidence.measured_ml, evidence.measured_part) == (0.5, "tumor_core")
    assert status("The tumor core volume is 3 ml.", file) is C
    place = check("The tumor involves the left frontal lobe.", file).claims[0].evidence
    assert place is not None and place.measured_part == "whole_tumor"


def test_a_mask_with_edema_only_is_held_to_the_whole_volume() -> None:
    voxels = box(blank(), (10, 19), (35, 49), (10, 29), 2).astype(np.uint8)
    data = nifti_gz(voxels, np.eye(4), orientation_known=True)
    file = MaskFile(path=Path("m"), read=lambda: data, labels="dataset501")
    assert status("The volume is 3 ml.", file) is V


def test_a_2d_image_is_never_read() -> None:
    def read() -> bytes:
        raise AssertionError("a 2D mask must not be read")

    facts = card(input_type=InputType.IMAGE_2D)
    file = MaskFile(path=Path("m"), read=read)
    for sentence in ("A left-sided mass is seen.", "The tumor involves the frontal lobe."):
        found = check(sentence, file, facts)
        assert (found.status, found.evidence) == (CV, IMAGE_2D)
    for sentence in ("The volume is 1 ml.", "The mass measures 10 mm."):
        found = check(sentence, file, facts)
        assert (found.status, found.evidence) == (CV, IMAGE_2D_MEASURE)
    assert check("The result is uncertain.", file, facts).status is NONE
    assert check("A left-sided mass is seen.", None, facts).status is CV


def test_no_tumor() -> None:
    found = check(
        "The tumor involves the left frontal lobe.", None, card(label=TumorLabel.NO_TUMOR)
    )
    assert (found.status, found.evidence) == (CV, NO_TUMOR)


# ------------------------------------------------------------------ sentences and evidence


def test_the_worst_claim_decides_and_only_its_evidence_is_shown() -> None:
    found = check("The tumor involves the left frontal lobe and measures 30 mm.", left_frontal())
    assert [c.status for c in found.claims] == [V, C]
    assert found.status is C
    assert found.evidence.startswith("Largest diameter")


def test_a_sentence_without_claims_gets_a_dash() -> None:
    assert status("Review by a qualified specialist is required.", left_frontal()) is NONE


def test_a_verified_place_does_not_confirm_the_type() -> None:
    found = check("A glioma is seen in the left frontal lobe.", left_frontal())
    assert found.status is V
    assert found.evidence.endswith(TYPE_UNCHECKED)


def test_region_evidence_keeps_share_ml_distance_and_the_whole_tumor_note() -> None:
    found = check("There is no involvement of the parietal lobe.", left_frontal())
    evidence = found.claims[0].evidence
    assert evidence is not None
    assert evidence.measured_part == "whole_tumor"
    assert evidence.part_note is not None and "whole tumor" in evidence.part_note
    (region,) = evidence.regions
    assert (region.zone, region.fraction, region.volume_ml) == ("not_involved", 0.0, 0.0)
    assert region.distance_mm == pytest.approx(11.0)
    assert "11.0 mm" in found.evidence


def test_side_evidence_keeps_the_split() -> None:
    evidence = check("A bilateral mass is seen.", box(blank(), (20, 39), (40, 49), (10, 19)))
    sides = evidence.claims[0].evidence.sides  # type: ignore[union-attr]
    assert sides is not None
    assert (sides.side.value, sides.left_ml, sides.right_ml) == ("bilateral", 1.0, 1.0)


def test_evidence_survives_storing_and_reading_back() -> None:
    report = Report(
        findings=["The tumor involves the left frontal lobe and the volume is 1 ml."],
        impression=["A left-sided mass is seen."],
        sources=[],
        model="m",
    )
    checks = CgvmReportChecker(atlas=ATLAS).check(report, card(), mask_file(left_frontal()))
    stored = StoredReport(report=report, checks=checks, checker="cgvm-1", test_fault=False)
    again = StoredReport.model_validate_json(stored.model_dump_json())
    assert again == stored
    assert isinstance(again.checks, Checks)


def test_the_sentence_evidence_always_fits() -> None:
    sentence = (
        "The tumor involves the left frontal lobe, parietal lobe, temporal lobe, occipital lobe, "
        "insula, thalamus and both frontal lobes."
    )
    found = check(sentence, left_frontal())
    assert 0 < len(found.evidence) <= 500


def test_same_mask_same_result() -> None:
    sentence = "The tumor involves the left frontal lobe and measures 12 mm."
    assert check(sentence, left_frontal()) == check(sentence, left_frontal())


def test_read_mask_reports_the_orientation_flag() -> None:
    data = nifti_gz(left_frontal().astype(np.uint8), np.eye(4), orientation_known=False)
    voxels, _, known = read_mask(data)
    assert not known and int(voxels.sum()) == 1000


# ------------------------------------------------------------------ the app is switched (D197)


def test_new_reports_are_checked_by_the_real_checker() -> None:
    assert registry.DEFAULT_CHECKER == "cgvm-1"
    assert registry.checker_is_mock("mock-check-1")  # older reports keep their banner
    assert not registry.checker_is_mock("cgvm-1")

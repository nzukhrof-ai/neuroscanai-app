"""Location facts of a scan that had to be aligned (app/cgvm/placement.py, D240), on the small
made-up atlas of the mask-facts tests: only what is true at every allowed position counts."""

import json
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest

from app.cgvm.checker import CgvmReportChecker
from app.cgvm.mask_facts import (
    Crossing,
    EmptyMaskError,
    Involvement,
    MaskFacts,
    Scheme,
    mask_facts,
    restatus,
)
from app.cgvm.placement import Placement, placed_facts, shifts
from app.cgvm.thresholds import THRESHOLDS
from app.inference.contract import Hemisphere, Region
from app.reports.contract import SentenceStatus
from app.reports.interfaces import MaskFile
from app.worker.parsing.volume import nifti_gz
from tests.test_cgvm_mask_facts import ATLAS, EYE, SHAPE, box
from tests.test_reports import card

HERE = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))
ERROR = (2.0, 6.0, 6.0)


def labels(x: tuple[int, int], y: tuple[int, int], z: tuple[int, int]) -> npt.NDArray[np.int16]:
    return box(np.zeros(SHAPE, dtype=np.int16), x, y, z)


def facts(
    mask: npt.NDArray[np.int16], error: tuple[float, float, float] = ERROR, matrix: Any = HERE
) -> MaskFacts:
    return placed_facts(mask, EYE, Scheme.BINARY, Placement(matrix, error), atlas=ATLAS)


def status(found: MaskFacts, region: Region) -> Involvement:
    return next(r for r in found.regions if r.region is region).overall.status


def test_far_from_every_border_the_answer_is_the_same_as_without_an_error() -> None:
    mask = labels((8, 18), (42, 50), (10, 18))
    exact, placed = mask_facts(mask, EYE, Scheme.BINARY, atlas=ATLAS), facts(mask)
    assert placed.side is exact.side is Hemisphere.LEFT
    assert placed.midline_crossing is exact.midline_crossing is Crossing.NO
    assert status(placed, Region.FRONTAL_LOBE) is Involvement.INVOLVED
    assert status(placed, Region.PARIETAL_LOBE) is Involvement.NOT_INVOLVED
    assert placed.volume_ml == exact.volume_ml
    assert placed.largest_diameter_3d_mm == exact.largest_diameter_3d_mm
    assert placed.position_error_mm == 6.0


def test_a_region_that_does_not_survive_the_error_is_uncertain() -> None:
    mask = labels((8, 18), (31, 35), (10, 18))  # frontal, but the border is 1 mm away
    exact = mask_facts(mask, EYE, Scheme.BINARY, atlas=ATLAS)
    assert status(exact, Region.FRONTAL_LOBE) is Involvement.INVOLVED
    placed = facts(mask)
    assert status(placed, Region.FRONTAL_LOBE) is Involvement.UNCERTAIN
    assert status(placed, Region.PARIETAL_LOBE) is Involvement.UNCERTAIN
    assert placed.side is Hemisphere.LEFT  # left to right the alignment is more exact


def test_a_side_that_does_not_survive_the_error_cannot_be_verified() -> None:
    mask = labels((24, 28), (42, 50), (10, 18))  # 1.5 mm left of the midline
    assert mask_facts(mask, EYE, Scheme.BINARY, atlas=ATLAS).side is Hemisphere.LEFT
    placed = facts(mask)
    assert placed.side is Hemisphere.CANNOT_VERIFY
    assert placed.midline_crossing is Crossing.UNCERTAIN
    assert placed.side_zones is not None and placed.side_zones[1] is Involvement.UNCERTAIN


def test_a_far_region_is_not_called_free_when_the_error_reaches_it() -> None:
    mask = labels((8, 18), (37, 45), (10, 18))  # 8 mm from the parietal lobe: 3 + 6 are needed
    exact = mask_facts(mask, EYE, Scheme.BINARY, atlas=ATLAS)
    if THRESHOLDS.not_involved_min_distance_mm <= 8:
        assert status(facts(mask, (1, 1, 1)), Region.PARIETAL_LOBE) is Involvement.NOT_INVOLVED
    assert status(exact, Region.PARIETAL_LOBE) is Involvement.NOT_INVOLVED
    assert status(facts(mask), Region.PARIETAL_LOBE) is Involvement.UNCERTAIN


def test_the_placement_moves_and_scales_the_outline_but_not_its_volume() -> None:
    small = np.zeros((40, 30, 30), dtype=np.int16)
    small[4:9, 21:25, 5:9] = 1  # at half the atlas's size, on another grid
    matrix = ((2.0, 0.0, 0.0, 0.0), (0.0, 2.0, 0.0, 0.0), (0.0, 0.0, 2.0, 0.0))
    placed = facts(small, matrix=matrix)
    assert placed.side is Hemisphere.LEFT
    assert status(placed, Region.FRONTAL_LOBE) is Involvement.INVOLVED
    assert placed.volume_ml == pytest.approx(0.08)  # 80 voxels of 1 mm in the scan


def test_an_outline_outside_the_atlas_names_nothing() -> None:
    far = ((1.0, 0.0, 0.0, 500.0), HERE[1], HERE[2])
    placed = facts(labels((8, 18), (42, 50), (10, 18)), matrix=far)
    assert placed.outside_atlas_fraction == 1.0
    assert all(r.overall.status is not Involvement.INVOLVED for r in placed.regions)


def test_an_empty_outline_is_refused_as_before() -> None:
    with pytest.raises(EmptyMaskError):
        facts(np.zeros(SHAPE, dtype=np.int16))


def test_the_positions_tried_reach_the_error_in_every_direction() -> None:
    moves = shifts(ERROR)
    assert not moves[0].any() and len(moves) == 53
    assert np.abs(moves).max(axis=0) == pytest.approx(ERROR)


def test_aligned_facts_cannot_be_judged_again_without_measuring() -> None:
    with pytest.raises(ValueError, match="measured again"):
        restatus(facts(labels((8, 18), (42, 50), (10, 18))), THRESHOLDS)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"matrix": [[1, 0, 0, 0]], "error_mm": [6, 12, 12]},
        {"matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "error_mm": [6, 12, 12]},
        {"matrix": [list(r) for r in HERE], "error_mm": [6, 12]},
        {"matrix": [list(r) for r in HERE], "error_mm": [0, 12, 12]},
        {"matrix": [list(r) for r in HERE], "error_mm": [6, 12, 60]},
        {"matrix": [[float("nan")] * 4] * 3, "error_mm": [6, 12, 12]},
    ],
)
def test_a_damaged_placement_is_refused(bad: object) -> None:
    with pytest.raises(ValueError):
        Placement.from_json(bad)


def test_a_placement_survives_being_stored() -> None:
    placement = Placement(HERE, (6.0, 12.0, 12.0))
    assert Placement.from_json(json.loads(json.dumps(placement.as_json()))) == placement


# ------------------------------------------------------------------ the checker uses it


def check(sentence: str, mask: npt.NDArray[np.int16], **position: Any) -> tuple[str, str]:
    packed = nifti_gz(mask.astype(np.uint8), EYE, orientation_known=True)
    file = MaskFile(path=None, read=lambda: packed, **position)  # type: ignore[arg-type]
    checked = CgvmReportChecker(atlas=ATLAS).check_sentences([sentence], card(), file)[0]
    return checked.status.value, checked.evidence


def test_the_checker_says_cannot_verify_where_the_position_decides() -> None:
    near_the_border = labels((8, 18), (31, 35), (10, 18))
    claim = "The tumor is in the frontal lobe."
    assert check(claim, near_the_border)[0] == SentenceStatus.VERIFIED.value
    found, evidence = check(claim, near_the_border, placement=Placement(HERE, ERROR))
    assert found == SentenceStatus.CANNOT_VERIFY.value
    assert "a position error of up to 6 mm is allowed" in evidence


def test_the_checker_still_verifies_and_contradicts_what_is_sure() -> None:
    mask = labels((8, 18), (42, 50), (10, 18))
    here = Placement(HERE, ERROR)
    assert check("The tumor is on the left.", mask, placement=here)[0] == "verified"
    assert check("The tumor is on the right.", mask, placement=here)[0] == "contradicted"
    assert check("The tumor is not on the right.", mask, placement=here)[0] == "verified"
    assert check("The tumor is in the parietal lobe.", mask, placement=here)[0] == "contradicted"


def test_a_misplaced_scan_without_an_alignment_verifies_no_location() -> None:
    """It is on the atlas grid by its header, which used to be enough."""
    mask = labels((8, 18), (42, 50), (10, 18))
    assert check("The tumor is on the left.", mask)[0] == "verified"
    assert check("The tumor is on the left.", mask, misplaced=True)[0] == "cannot_verify"
    volume = f"The volume is {mask.sum() / 1000:.1f} mL."
    assert check(volume, mask, misplaced=True)[0] == "verified"

"""The closer look at the sella and the middle of the head (app/cgvm/sella.py, D242).

Positions are checked on the committed piece of the MNI head itself, turned and shifted: there the
right answer is known. The rules are checked on a small made-up atlas with a sellar region.
"""

import hashlib
import json
from dataclasses import replace
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from scipy import ndimage

from app.cgvm import sella
from app.cgvm.atlas import (
    ATLAS_DIR,
    FLAG_MIDLINE,
    Atlas,
    Side,
    label_value,
    load_atlas,
    split_label,
)
from app.cgvm.checker import CgvmReportChecker
from app.cgvm.mask_facts import Crossing, Involvement, MaskFacts, Scheme
from app.cgvm.placement import Placement, SellaPlacement, placed_facts
from app.cgvm.sella import SellaFit, load_sella_template, locate
from app.inference.contract import Hemisphere, Region
from app.reports.interfaces import MaskFile
from app.worker.parsing.volume import nifti_gz
from tests.test_cgvm_mask_facts import ATLAS, EYE, SHAPE, box
from tests.test_reports import card

ONE = (1.0, 1.0, 1.0)
HERE = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))

# ------------------------------------------------------------------ the template


def table() -> dict[str, Any]:
    found: dict[str, Any] = json.loads(
        (ATLAS_DIR / sella.TEMPLATE_TABLE).read_text(encoding="utf-8")
    )
    return found


def test_the_template_is_the_built_one_and_carries_its_licence() -> None:
    data = (ATLAS_DIR / sella.TEMPLATE_FILE).read_bytes()
    assert hashlib.sha256(data).hexdigest() == table()["sha256"]
    assert "McConnell Brain Imaging Centre" in table()["licence"]
    assert "Permission to use, copy, modify, and distribute" in table()["licence"]


@pytest.mark.parametrize(
    ("name", "mni_mm", "inside"),
    [
        ("pituitary gland", (0, 3, -32), True),
        ("pituitary stalk", (0, 2, -24), True),
        ("optic chiasm", (0, 5, -18), True),
        ("pons", (0, -25, -32), False),
        ("clivus", (0, -14, -42), False),
        ("temporal lobe", (30, 3, -30), False),
        ("frontal lobe", (0, 30, -18), False),
    ],
)
def test_the_sellar_region_is_the_sella_and_the_space_above_it(
    name: str, mni_mm: tuple[int, int, int], inside: bool
) -> None:
    """One definition, the region map's, looked up at places of the MNI head."""
    template, atlas = load_sella_template(), load_atlas()
    voxel = np.array(mni_mm) - np.array(table()["first_voxel_mm"])
    x, y, z = np.rint(template.to_atlas[:3, :3] @ voxel + template.to_atlas[:3, 3]).astype(int)
    label = int(atlas.labels[x, y, z])
    assert (label != 0 and split_label(label)[0] is Region.SELLAR_REGION) is inside, name


# ------------------------------------------------------------------ finding it


def head(
    degrees: float, shift: tuple[float, float, float]
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float64]]:
    """(a scan holding the template turned about the front-back axis, template -> scan voxels)."""
    picture = load_sella_template().picture
    a = np.radians(degrees)
    turn = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
    matrix = np.eye(4)
    centre = np.array(picture.shape) / 2
    matrix[:3, :3], matrix[:3, 3] = turn, 60.0 - turn @ centre + shift
    back = np.linalg.inv(matrix)
    scan = ndimage.affine_transform(
        picture, back[:3, :3], back[:3, 3], output_shape=(120, 120, 120), order=1
    )
    return np.asarray(scan, dtype=np.float32), matrix


def at_sella(matrix: npt.NDArray[np.float64], right: float = 0.0) -> npt.NDArray[np.bool_]:
    """A ball of 7 mm in the sellar region of that scan, `right` mm to the right."""
    template = load_sella_template()
    x, y, z = sella.zone_voxels(load_atlas()).mean(axis=0)
    middle = np.array([x + right, y, z, 1.0])
    centre = (matrix @ np.linalg.inv(template.to_atlas) @ middle)[:3]
    away = [(np.arange(120) - c) ** 2 for c in centre]
    return np.asarray(away[0][:, None, None] + away[1][:, None] + away[2] <= 49)


def brain_placement(
    matrix: npt.NDArray[np.float64], wrong: tuple[float, float, float]
) -> Placement:
    """What the alignment of the brain might say: right but for `wrong` mm."""
    to_atlas = load_sella_template().to_atlas @ np.linalg.inv(matrix)
    to_atlas[:3, 3] += wrong
    rows = tuple((float(a), float(b), float(c), float(d)) for a, b, c, d in to_atlas[:3])
    return Placement(rows, (6.0, 12.0, 12.0))


@pytest.mark.parametrize("wrong", [(3, 7, -6), (-4, 9, -8)])
def test_the_sella_and_the_middle_are_found_from_a_wrong_start(
    wrong: tuple[float, float, float],
) -> None:
    """The second alone sends a single search 2 cm away in a real scan (PIT_29)."""
    scan, matrix = head(6, (3, -4, 5))
    tumor = at_sella(matrix, right=8)
    scan[tumor] = scan.max()  # bright, and on one side only: it must not pull the middle
    fit = locate(scan, tumor, ONE, brain_placement(matrix, wrong), atlas=load_atlas())
    assert fit is not None and fit.placement is not None, fit
    truth = load_sella_template().to_atlas @ np.linalg.inv(matrix)
    zone = sella.zone_voxels(load_atlas())[::97]
    found, right = np.eye(4), np.linalg.inv(truth)
    found[:3] = fit.to_atlas
    back = np.linalg.inv(found)
    off = (zone @ back[:3, :3].T + back[:3, 3]) - (zone @ right[:3, :3].T + right[:3, 3])
    assert np.linalg.norm(off, axis=1).max() < 2.0
    # The middle of the head: x = 0 mm in the template, wherever the scan lies.
    where = np.array([[-table()["first_voxel_mm"][0], y, z, 1] for y in (30, 60) for z in (30, 60)])
    assert np.abs(where @ matrix.T @ np.array(fit.plane)).max() < 1.0


def test_a_tumor_far_from_the_sella_is_not_looked_at() -> None:
    scan = np.ones((120, 120, 120), dtype=np.float32)
    tumor = np.zeros(scan.shape, dtype=bool)
    tumor[100:110, 100:110, 100:110] = True
    placement = brain_placement(head(0, (0, 0, 0))[1], (0, 0, 0))
    assert locate(scan, tumor, ONE, placement, atlas=load_atlas()) is None


def test_without_a_tumor_or_a_sellar_region_nothing_is_near() -> None:
    some = np.zeros(SHAPE, dtype=bool)
    assert not sella.is_near(some, BRAIN, SELLAR, ONE)
    some[25:35, 27:35, 9:17] = True
    assert sella.is_near(some, BRAIN, SELLAR, ONE)
    assert not sella.is_near(some, BRAIN, ATLAS, ONE)  # that map has no sellar region


def test_a_picture_without_detail_has_no_middle() -> None:
    flat, none = np.ones((90, 90, 90), dtype=np.float32), np.zeros((90, 90, 90), dtype=bool)
    _, likeness = sella._middle(flat, none, ONE, np.full(3, 45.0), (4.0, 0.0, 0.0), 1)
    assert _fit(likeness=likeness).reason == "halves_not_alike"


def _fit(**changes: Any) -> SellaFit:
    values: dict[str, Any] = {
        "to_atlas": np.eye(4)[:3], "agreeing": 4, "disagreement_mm": 1.0,
        "moved_mm": (1.0, 2.0, 3.0), "scale": 1.0, "plane": (1.0, 0.0, 0.0, -29.5),
        "plane_disagreement_mm": 0.2, "likeness": 0.9, **changes,
    }  # fmt: skip
    return SellaFit(**values)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"disagreement_mm": 3.1}, "runs_disagree"),
        ({"agreeing": 2}, "runs_disagree"),
        ({"moved_mm": (6.1, 0.0, 0.0)}, "moved_too_far"),
        ({"moved_mm": (0.0, 0.0, -12.1)}, "moved_too_far"),
        ({"scale": 0.8}, "scale"),
        ({"plane_disagreement_mm": 1.6}, "middle_runs_disagree"),
        ({"likeness": 0.5}, "halves_not_alike"),
    ],
)
def test_a_doubtful_fit_is_not_used_and_says_why(changes: dict[str, Any], reason: str) -> None:
    assert _fit().placement is not None and _fit().as_json()["used"] is True
    assert _fit(**changes).placement is None
    assert _fit(**changes).as_json()["reason"] == reason


# ------------------------------------------------------------------ the rules


def _with_sellar_region() -> Atlas:
    """The atlas of the mask-facts tests with a sellar region of 20 x 14 x 14 round the middle."""
    labels, flags = ATLAS.labels.copy(), ATLAS.flags.copy()
    labels[20:30, 24:38, 6:20] = label_value(Region.SELLAR_REGION, Side.LEFT)
    labels[30:40, 24:38, 6:20] = label_value(Region.SELLAR_REGION, Side.RIGHT)
    flags[20:40, 24:38, 6:20] = FLAG_MIDLINE
    return Atlas(labels, flags, ATLAS.spacing_mm, ATLAS.midline_x)


SELLAR = _with_sellar_region()
BRAIN = Placement(HERE, (6.0, 12.0, 12.0))
CLOSER = SellaPlacement(HERE, (4.0, 5.0, 5.0), (1.0, 0.0, 0.0, -29.5), 3.0)
BOTH = replace(BRAIN, sella=CLOSER)
Y, Z = (27, 34), (9, 16)


def tumor(x: tuple[int, int], y: tuple[int, int] = Y) -> npt.NDArray[np.int16]:
    return box(np.zeros(SHAPE, dtype=np.int16), x, y, Z)


def facts(mask: npt.NDArray[np.int16], placement: Placement) -> MaskFacts:
    return placed_facts(mask, EYE, Scheme.BINARY, placement, atlas=SELLAR)


def zone(found: MaskFacts, region: Region = Region.SELLAR_REGION) -> Involvement:
    return next(r for r in found.regions if r.region is region).overall.status


def test_a_small_tumor_in_the_sella_gets_its_side_and_region() -> None:
    mask = tumor((23, 36))  # 14 mm wide, across the middle
    before, now = facts(mask, BRAIN), facts(mask, BOTH)
    assert (before.side, zone(before)) == (Hemisphere.CANNOT_VERIFY, Involvement.UNCERTAIN)
    assert (now.side, zone(now)) == (Hemisphere.MIDLINE, Involvement.INVOLVED)
    assert now.midline_crossing is Crossing.YES and now.sella_error_mm == 5.0
    assert now.volume_ml == before.volume_ml
    # Every other region keeps the answer of the whole brain's alignment.
    for old, new in zip(before.regions, now.regions, strict=True):
        assert old == new or new.region is Region.SELLAR_REGION


def test_a_tumor_on_one_side_of_the_sella_is_not_called_midline() -> None:
    """As PIT_101: inside the sellar region, but wholly to the right of the middle."""
    found = facts(tumor((34, 39)), BOTH)
    assert (found.side, zone(found)) == (Hemisphere.RIGHT, Involvement.INVOLVED)
    assert facts(tumor((20, 25)), BOTH).side is Hemisphere.LEFT


@pytest.mark.parametrize("x", [(28, 37), (30, 38), (28, 31)])
def test_between_midline_and_one_side_the_side_cannot_be_verified(x: tuple[int, int]) -> None:
    """Mostly on one side; wholly on one side but not for certain; central but too small for the
    3 mm error."""
    found = facts(tumor(x), BOTH)
    assert (found.side, zone(found)) == (Hemisphere.CANNOT_VERIFY, Involvement.INVOLVED)


def test_a_central_tumor_of_18_mm_is_midline_in_spite_of_the_error() -> None:
    """As wide as PIT_29's: 3 mm to either side leaves a third of it across the middle."""
    assert facts(tumor((22, 39)), BOTH).side is Hemisphere.MIDLINE


def test_a_tumor_the_error_can_move_out_of_the_sella_changes_nothing() -> None:
    mask = tumor((23, 36), (39, 46))
    assert facts(mask, BOTH) == facts(mask, BRAIN)


def test_a_side_that_is_sure_already_is_not_asked_again() -> None:
    """A large tumor on the left that also reaches into the sella."""
    mask = tumor((3, 21), (27, 34))
    small = Placement(HERE, (2.0, 2.0, 2.0))
    left = facts(mask, small)
    assert left.side is Hemisphere.LEFT
    assert facts(mask, replace(small, sella=CLOSER)) == left


def test_the_closer_placement_survives_being_stored() -> None:
    assert Placement.from_json(json.loads(json.dumps(BOTH.as_json()))) == BOTH
    assert "sella" not in BRAIN.as_json()  # as before D242


@pytest.mark.parametrize(
    "bad",
    [
        {"plane": [1, 0, 0]},
        {"plane": [-1, 0, 0, 0]},
        {"plane": [float("nan"), 0, 0, 0]},
        {"plane": None},
        {"plane_error_mm": 0},
        {"error_mm": [4, 5, 50]},
        {"matrix": [[1, 0, 0, 0]]},
    ],
)
def test_a_damaged_closer_placement_is_refused(bad: dict[str, Any]) -> None:
    stored = BOTH.as_json()
    stored["sella"] = {**stored["sella"], **bad}
    with pytest.raises(ValueError):
        Placement.from_json(stored)
    with pytest.raises(ValueError):
        Placement.from_json({**BRAIN.as_json(), "sella": "x"})


def check(sentence: str, mask: npt.NDArray[np.int16], placement: Placement) -> tuple[str, str]:
    packed = nifti_gz(mask.astype(np.uint8), EYE, orientation_known=True)
    file = MaskFile(path=None, read=lambda: packed, placement=placement)  # type: ignore[arg-type]
    found = CgvmReportChecker(atlas=SELLAR).check_sentences([sentence], card(), file)[0]
    return found.status.value, found.evidence


def test_the_report_check_uses_the_same_answer_and_names_its_error() -> None:
    mask = tumor((23, 36))
    for claim in ("The tumor is in the sellar region.", "The tumor is in the midline."):
        assert check(claim, mask, BRAIN)[0] == "cannot_verify"
        found, evidence = check(claim, mask, BOTH)
        assert found == "verified"
        assert "round the sella; a position error of up to 5 mm is allowed" in evidence
    assert check("The tumor is on the left.", mask, BOTH)[0] == "cannot_verify"
    found, evidence = check("The tumor is in the frontal lobe.", mask, BOTH)
    assert found == "cannot_verify" and "up to 12 mm is allowed" in evidence
    assert check("The tumor is in the midline.", tumor((34, 39)), BOTH)[0] == "contradicted"

"""Mask facts (D139 to D141). Synthetic volumes only: a small made-up atlas and boxes of tumor.

The small atlas is 60 x 60 x 40 voxels at 1 mm, RAS+, midline plane at x = 29.5:
  frontal lobe   y >= 30          (left x <= 29, right x >= 30)
  parietal lobe  y < 30
  corpus callosum x 27..32, y 20..40, z 25..30, flagged midline
  voxels with z < 5 in the frontal lobe are flagged "filled"; a 2-voxel border has no region.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import pytest

from app.cgvm.atlas import FLAG_FILLED, FLAG_MIDLINE, Atlas, Side, label_value
from app.cgvm.mask_facts import (
    Crossing,
    EmptyMaskError,
    GridError,
    Involvement,
    MaskFacts,
    RegionFacts,
    Scheme,
    TumorPart,
    mask_facts,
)
from app.inference.contract import Hemisphere, Region

SHAPE = (60, 60, 40)
EYE = np.eye(4)


def _atlas() -> Atlas:
    labels = np.zeros(SHAPE, dtype=np.uint8)
    flags = np.zeros(SHAPE, dtype=np.uint8)
    x = np.arange(SHAPE[0])[:, None, None]
    y = np.arange(SHAPE[1])[None, :, None]
    z = np.arange(SHAPE[2])[None, None, :]
    left = np.broadcast_to(x <= 29, SHAPE)
    front = np.broadcast_to(y >= 30, SHAPE)

    def put(region: Region, where: npt.NDArray[np.bool_]) -> None:
        labels[where & left] = label_value(region, Side.LEFT)
        labels[where & ~left] = label_value(region, Side.RIGHT)

    put(Region.FRONTAL_LOBE, front)
    put(Region.PARIETAL_LOBE, ~front)
    cc = np.broadcast_to(
        (x >= 27) & (x <= 32) & (y >= 20) & (y <= 40) & (z >= 25) & (z <= 30), SHAPE
    )
    put(Region.CORPUS_CALLOSUM, cc)
    flags[cc] |= FLAG_MIDLINE
    flags[front & np.broadcast_to(z < 5, SHAPE) & ~cc] |= FLAG_FILLED
    border = np.ones(SHAPE, dtype=bool)
    border[2:-2, 2:-2, 2:-2] = False
    labels[border] = 0
    flags[border] = 0
    return Atlas(labels=labels, flags=flags, spacing_mm=(1.0, 1.0, 1.0), midline_x=29.5)


ATLAS = _atlas()


def box(
    mask: npt.NDArray[np.int16],
    x: tuple[int, int],
    y: tuple[int, int],
    z: tuple[int, int],
    value: int = 1,
) -> npt.NDArray[np.int16]:
    """Fill an inclusive box of the mask with value; returns the mask."""
    mask[x[0] : x[1] + 1, y[0] : y[1] + 1, z[0] : z[1] + 1] = value
    return mask


def empty() -> npt.NDArray[np.int16]:
    return np.zeros(SHAPE, dtype=np.int16)


def facts(
    mask: npt.NDArray[np.int16], scheme: Scheme = Scheme.BINARY, **kwargs: object
) -> MaskFacts:
    return mask_facts(mask, kwargs.pop("affine", EYE), scheme, atlas=ATLAS, **kwargs)  # type: ignore[arg-type]


def region(result: MaskFacts, which: Region) -> RegionFacts:
    return next(r for r in result.regions if r.region is which)


LEFT_FRONT = ((10, 19), (35, 44), (10, 19))  # 1000 voxels = 1 mL, left frontal, 6 mm from parietal


# ---------- orientation: left is left, the mirror is right ----------


def test_blob_on_the_left_is_left() -> None:
    result = facts(box(empty(), *LEFT_FRONT))
    assert result.side is Hemisphere.LEFT
    assert result.side_facts is not None and result.side_facts.left_fraction == 1.0
    assert region(result, Region.FRONTAL_LOBE).left.status is Involvement.INVOLVED
    assert region(result, Region.FRONTAL_LOBE).right.status is Involvement.NOT_INVOLVED


def test_its_mirror_is_right() -> None:
    result = facts(np.flip(box(empty(), *LEFT_FRONT), axis=0).copy())
    assert result.side is Hemisphere.RIGHT
    assert region(result, Region.FRONTAL_LOBE).right.status is Involvement.INVOLVED
    assert region(result, Region.FRONTAL_LOBE).left.status is Involvement.NOT_INVOLVED


def _store(
    mask: npt.NDArray[np.int16], codes: str
) -> tuple[npt.NDArray[np.int16], npt.NDArray[np.float64]]:
    """The same anatomy written to disk in another axis order (codes such as 'LAS', 'PSR')."""
    world = {"R": (0, 1), "L": (0, -1), "A": (1, 1), "P": (1, -1), "S": (2, 1), "I": (2, -1)}
    data = mask
    affine = np.zeros((4, 4))
    affine[3, 3] = 1
    axes = [world[c][0] for c in codes]
    data = np.transpose(mask, axes)
    for out_axis, c in enumerate(codes):
        ras_axis, sign = world[c]
        affine[ras_axis, out_axis] = sign
        if sign < 0:
            data = np.flip(data, axis=out_axis)
            affine[ras_axis, 3] = SHAPE[ras_axis] - 1
    return np.ascontiguousarray(data), affine


@pytest.mark.parametrize("codes", ["LAS", "LPS", "RPI", "ASR", "PSL"])
def test_any_stored_orientation_gives_the_same_facts(codes: str) -> None:
    mask = box(empty(), *LEFT_FRONT)
    stored, affine = _store(mask, codes)
    assert facts(stored, affine=affine) == facts(mask)
    mirrored, affine = _store(np.flip(mask, axis=0).copy(), codes)
    assert facts(mirrored, affine=affine).side is Hemisphere.RIGHT


def test_same_input_same_facts() -> None:
    mask = box(box(empty(), (20, 39), (25, 34), (5, 14)), (27, 32), (21, 23), (26, 28))
    assert facts(mask) == facts(mask.copy())


# ---------- three-zone region rules ----------


def _split(total: tuple[int, int, int], in_parietal: int) -> npt.NDArray[np.int16]:
    """nx * ny * nz voxels in the left frontal lobe, in_parietal of them moved to y = 29."""
    nx, ny, nz = total
    mask = box(empty(), (3, 2 + nx), (30, 29 + ny), (5, 4 + nz))
    moved = 0
    for i in range(3, 3 + nx):
        for k in range(5, 5 + nz):
            if moved == in_parietal:
                return mask
            mask[i, 29 + ny, k] = 0  # take one voxel from the far end ...
            mask[i, 29, k] = 1  # ... and put it in the parietal lobe, touching the rest
            moved += 1
    return mask


def test_involved_at_exactly_ten_percent() -> None:
    result = facts(_split((10, 10, 10), 100))
    parietal = region(result, Region.PARIETAL_LOBE).left
    assert parietal.fraction == 0.10 and parietal.status is Involvement.INVOLVED


def test_just_under_ten_percent_and_one_ml_is_uncertain() -> None:
    parietal = region(facts(_split((10, 10, 10), 99)), Region.PARIETAL_LOBE).left
    assert parietal.fraction == 0.099 and parietal.status is Involvement.UNCERTAIN


def _big_with_parietal(in_parietal: int) -> npt.NDArray[np.int16]:
    """14 mL in the left frontal lobe plus in_parietal voxels (up to 1000) touching it behind."""
    mask = box(empty(), (3, 27), (30, 49), (5, 32))  # 25 x 20 x 28 = 14000
    part = box(empty(), (3, 27), (26, 29), (5, 14))  # 25 x 4 x 10 = 1000
    coords = np.argwhere(part)[:in_parietal]
    mask[tuple(coords.T)] = 1
    return mask


def test_involved_at_one_ml_even_under_ten_percent() -> None:
    parietal = region(facts(_big_with_parietal(1000)), Region.PARIETAL_LOBE).left
    assert parietal.volume_ml == 1.0 and parietal.fraction < 0.10
    assert parietal.status is Involvement.INVOLVED


def test_just_under_one_ml_is_uncertain() -> None:
    parietal = region(facts(_big_with_parietal(999)), Region.PARIETAL_LOBE).left
    assert parietal.volume_ml == 0.999 and parietal.status is Involvement.UNCERTAIN


def test_not_involved_at_exactly_five_mm() -> None:
    parietal = region(facts(box(empty(), (5, 14), (34, 43), (10, 19))), Region.PARIETAL_LOBE)
    assert parietal.left.distance_mm == 5.0 and parietal.left.status is Involvement.NOT_INVOLVED
    assert parietal.overall.status is Involvement.NOT_INVOLVED


def test_four_mm_away_is_uncertain() -> None:
    parietal = region(facts(box(empty(), (5, 14), (33, 42), (10, 19))), Region.PARIETAL_LOBE).left
    assert parietal.distance_mm == 4.0 and parietal.status is Involvement.UNCERTAIN


def test_a_small_island_does_not_pull_the_tumor_into_a_region() -> None:
    """Under 1% in the region and the rest of the tumor far away: not involved."""
    mask = box(
        box(empty(), (5, 14), (40, 49), (10, 19)), (5, 5), (10, 14), (10, 10)
    )  # 5 voxels, y=10
    parietal = region(facts(mask), Region.PARIETAL_LOBE).left
    assert 0 < parietal.fraction < 0.01
    assert parietal.distance_mm == 11.0 and parietal.status is Involvement.NOT_INVOLVED


def test_a_small_attached_part_is_uncertain() -> None:
    parietal = region(facts(_split((10, 10, 10), 5)), Region.PARIETAL_LOBE).left
    assert parietal.fraction == 0.005 and parietal.status is Involvement.UNCERTAIN


def test_far_regions_have_no_distance() -> None:
    result = facts(box(empty(), (5, 9), (50, 54), (10, 14)))
    parietal_right = region(result, Region.PARIETAL_LOBE).right
    assert parietal_right.distance_mm is None and parietal_right.status is Involvement.NOT_INVOLVED


def test_filled_share_and_outside_atlas_share() -> None:
    mask = box(empty(), (10, 19), (40, 49), (0, 9))  # z 0-1 outside the atlas, z 2-4 filled
    result = facts(mask)
    frontal = region(result, Region.FRONTAL_LOBE).left
    assert result.outside_atlas_fraction == 0.2
    assert frontal.filled_fraction == 0.3 and result.filled_fraction == 0.3
    assert frontal.fraction == 0.8


# ---------- side ----------


def test_midline_small_tumor_in_midline_structures() -> None:
    mask = box(empty(), (26, 33), (25, 34), (25, 32))  # 0.64 mL, 360 voxels in the corpus callosum
    result = facts(mask)
    assert result.volume_ml == 0.64
    assert result.side_facts is not None and result.side_facts.midline_structure_fraction == 0.5625
    assert result.side is Hemisphere.MIDLINE


def test_bilateral_with_one_ml_on_each_side() -> None:
    result = facts(box(empty(), (20, 39), (40, 49), (5, 14)))
    assert result.side is Hemisphere.BILATERAL
    assert result.midline_crossing is Crossing.YES


def test_split_small_tumor_cannot_be_verified() -> None:
    result = facts(box(empty(), (24, 35), (40, 49), (5, 9)))  # 0.3 mL each side
    assert result.side is Hemisphere.CANNOT_VERIFY
    assert result.midline_crossing is Crossing.YES  # half of it is across


def test_ninety_percent_on_one_side_is_that_side() -> None:
    mask = box(
        box(empty(), (10, 19), (40, 49), (5, 13)), (30, 39), (40, 49), (14, 14)
    )  # 900 left, 100 right
    result = facts(mask)
    assert result.side_facts is not None and result.side_facts.left_fraction == 0.9
    assert result.side is Hemisphere.LEFT
    assert result.midline_crossing is Crossing.YES  # 10% across


# ---------- midline crossing ----------


def test_crossing_yes_by_volume_alone() -> None:
    mask = box(
        box(empty(), (2, 29), (3, 27), (2, 23)), (30, 39), (3, 12), (2, 11)
    )  # 14.7 mL + 1 mL
    result = facts(mask)
    assert result.side_facts is not None and result.side_facts.right_fraction < 0.10
    assert result.side_facts.right_ml == 1.0
    assert result.midline_crossing is Crossing.YES
    assert result.side is Hemisphere.LEFT


@pytest.mark.parametrize(("x_hi", "expected"), [(24, Crossing.NO), (25, Crossing.UNCERTAIN)])
def test_crossing_no_needs_five_mm_from_the_plane(x_hi: int, expected: Crossing) -> None:
    result = facts(box(empty(), (5, x_hi), (40, 49), (5, 14)))
    assert result.side_facts is not None
    assert result.side_facts.distance_to_plane_mm == 29.5 - x_hi
    assert result.midline_crossing is expected


def test_crossing_no_with_a_far_island_across() -> None:
    mask = box(box(empty(), (5, 14), (40, 49), (5, 14)), (45, 45), (40, 44), (5, 5))
    result = facts(mask)
    assert result.side_facts is not None and 0 < result.side_facts.right_fraction < 0.01
    assert result.midline_crossing is Crossing.NO


def test_crossing_uncertain_between_one_and_ten_percent() -> None:
    mask = box(
        box(empty(), (5, 14), (40, 49), (5, 14)), (35, 39), (40, 49), (5, 5)
    )  # 50 voxels across
    assert facts(mask).midline_crossing is Crossing.UNCERTAIN


# ---------- part measured: core or whole tumor ----------


def test_brats2021_core_under_one_ml_uses_the_whole_tumor() -> None:
    mask = box(
        box(empty(), (5, 24), (35, 44), (5, 19), value=2), (10, 14), (35, 44), (8, 17), value=4
    )
    result = facts(mask, Scheme.BRATS2021)
    assert result.part is TumorPart.WHOLE_TUMOR
    assert result.part_note is not None and "0.50 mL" in result.part_note
    assert result.volume_ml == 3.0


@pytest.mark.parametrize(
    ("scheme", "core_value"),
    [
        (Scheme.BRATS2021, 4),
        (Scheme.BRATS2021, 1),
        (Scheme.BRATS2023, 3),
        (Scheme.BRATS2023, 1),
        (Scheme.DATASET501, 1),
    ],
)
def test_core_of_one_ml_is_measured(scheme: Scheme, core_value: int) -> None:
    mask = box(box(empty(), (2, 25), (32, 55), (2, 30), value=2), *LEFT_FRONT, value=core_value)
    result = facts(mask, scheme)
    assert result.part is TumorPart.TUMOR_CORE and result.part_note is None
    assert result.volume_ml == 1.0


def test_brats2023_enhancing_and_necrotic_both_count_as_core() -> None:
    mask = box(
        box(empty(), (10, 19), (35, 44), (10, 14), value=1), (10, 19), (35, 44), (15, 19), value=3
    )
    result = facts(mask, Scheme.BRATS2023)
    assert result.part is TumorPart.TUMOR_CORE and result.volume_ml == 1.0


def test_binary_mask_measures_the_whole_tumor_and_says_so() -> None:
    result = facts(box(empty(), *LEFT_FRONT))
    assert result.part is TumorPart.WHOLE_TUMOR
    assert result.part_note == "The mask has no tumor core label; the whole tumor is measured."


def test_label_outside_the_scheme_is_refused() -> None:
    with pytest.raises(ValueError, match=r"\[3\]"):
        facts(box(empty(), *LEFT_FRONT, value=3), Scheme.BRATS2021)


def test_empty_mask_is_refused() -> None:
    with pytest.raises(EmptyMaskError):
        facts(empty())


# ---------- size ----------


def test_volume_and_diameters_of_a_box() -> None:
    result = facts(box(empty(), (10, 19), (40, 45), (10, 13)))  # 10 x 6 x 4 voxels
    assert result.volume_ml == 0.24
    assert result.largest_diameter_3d_mm == pytest.approx(np.sqrt(9**2 + 5**2 + 3**2))
    assert result.largest_axial_diameter_mm == pytest.approx(np.sqrt(9**2 + 5**2))


def test_diameters_of_a_sphere() -> None:
    x, y, z = np.ogrid[: SHAPE[0], : SHAPE[1], : SHAPE[2]]
    sphere = ((x - 15) ** 2 + (y - 40) ** 2 + (z - 20) ** 2 <= 100).astype(np.int16)  # radius 10
    result = facts(sphere)
    assert result.largest_diameter_3d_mm == pytest.approx(20.0)
    assert result.largest_axial_diameter_mm == pytest.approx(20.0)
    assert result.volume_ml == pytest.approx(4 / 3 * np.pi * 1000 / 1000, rel=0.05)


def test_a_flat_tumor_still_gets_a_diameter() -> None:
    result = facts(box(empty(), (10, 19), (40, 40), (10, 10)))  # a line of 10 voxels
    assert result.largest_diameter_3d_mm == 9.0 and result.largest_axial_diameter_mm == 9.0


# ---------- unknown orientation, wrong grid ----------


def test_unknown_orientation_keeps_size_but_no_place() -> None:
    affine = np.diag([2.0, 1.0, 1.0, 1.0])
    result = mask_facts(
        box(empty(), (10, 19), (40, 45), (10, 13)),
        affine,
        Scheme.BINARY,
        orientation_known=False,
        atlas=ATLAS,
    )
    assert result.side is Hemisphere.CANNOT_VERIFY
    assert result.midline_crossing is Crossing.UNCERTAIN
    assert result.regions == () and result.side_facts is None
    assert result.largest_axial_diameter_mm is None
    assert result.volume_ml == 0.48
    assert result.largest_diameter_3d_mm == pytest.approx(np.sqrt(18**2 + 5**2 + 3**2))


def test_wrong_shape_is_refused() -> None:
    with pytest.raises(GridError, match="shape"):
        facts(np.ones((10, 10, 10), dtype=np.int16))


def test_wrong_voxel_size_is_refused() -> None:
    with pytest.raises(GridError, match="voxel size"):
        facts(box(empty(), *LEFT_FRONT), affine=np.diag([1.0, 1.0, 2.0, 1.0]))


def test_oblique_mask_is_refused() -> None:
    angle = np.deg2rad(10)
    affine = np.eye(4)
    affine[:2, :2] = [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
    with pytest.raises(GridError, match="oblique"):
        facts(box(empty(), *LEFT_FRONT), affine=affine)


def test_non_integer_mask_is_refused() -> None:
    with pytest.raises(ValueError, match="integers"):
        facts(box(empty(), *LEFT_FRONT).astype(np.float32))


def test_every_region_is_reported_in_order() -> None:
    result = facts(box(empty(), *LEFT_FRONT))
    assert [r.region for r in result.regions] == list(Region)
    absent = region(result, Region.SELLAR_REGION)
    assert absent.overall.status is Involvement.NOT_INVOLVED and absent.overall.distance_mm is None

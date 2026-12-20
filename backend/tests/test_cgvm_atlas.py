"""The committed 12-region map (D137, D138) and one synthetic tumor placed on it."""

from __future__ import annotations

import hashlib

import numpy as np
import pytest

from app.cgvm.atlas import (
    ALL_LABELS,
    ATLAS_DIR,
    FLAG_FILLED,
    FLAG_MIDLINE,
    FLAGS_FILE,
    MAP_FILE,
    REGION_CODES,
    Side,
    label_value,
    load_atlas,
    read_table,
)
from app.cgvm.mask_facts import Crossing, Involvement, Scheme, mask_facts
from app.inference.contract import Hemisphere, Region

ATLAS = load_atlas()
TABLE = read_table()


def _region(value_region: Region) -> np.ndarray:
    return np.asarray((ATLAS.labels // 10) == REGION_CODES[value_region])


def test_grid_is_the_brats_sri24_grid() -> None:
    assert ATLAS.shape == (240, 240, 155)
    assert ATLAS.spacing_mm == (1.0, 1.0, 1.0)
    assert ATLAS.midline_x == 119.5


def test_every_region_and_side_is_present_and_in_the_table() -> None:
    present = set(np.unique(ATLAS.labels).tolist())
    assert present == {0, *ALL_LABELS}
    assert [row["value"] for row in TABLE["labels"]] == list(ALL_LABELS)
    assert {row["region"] for row in TABLE["labels"]} == {r.value for r in Region}
    for row in TABLE["labels"]:
        assert row["volume_ml"] >= 0.25, row


def test_table_checksums_match_the_files() -> None:
    for name in (MAP_FILE, FLAGS_FILE):
        assert (
            hashlib.sha256((ATLAS_DIR / name).read_bytes()).hexdigest()
            == TABLE["files_sha256"][name]
        )


def test_left_labels_are_left_of_the_plane() -> None:
    x = np.arange(240)[:, None, None]
    sides = ATLAS.labels % 10
    assert not np.any((sides == Side.LEFT) & (x > ATLAS.midline_x))
    assert not np.any((sides == Side.RIGHT) & (x < ATLAS.midline_x))


def test_anatomy_points_the_right_way() -> None:
    """RAS+: frontal in front of occipital, cerebellum below the parietal lobe."""

    def centre(region: Region) -> np.ndarray:
        return np.asarray(np.argwhere(_region(region)).mean(axis=0))

    assert centre(Region.FRONTAL_LOBE)[1] > centre(Region.OCCIPITAL_LOBE)[1] + 50
    assert centre(Region.CEREBELLUM)[2] < centre(Region.PARIETAL_LOBE)[2] - 30
    assert centre(Region.SELLAR_REGION)[1] > centre(Region.BRAINSTEM)[1]


def test_flags() -> None:
    filled = (ATLAS.flags & FLAG_FILLED) > 0
    midline = (ATLAS.flags & FLAG_MIDLINE) > 0
    assert not np.any(ATLAS.flags[ATLAS.labels == 0])
    for region in (Region.VENTRICLES, Region.SELLAR_REGION, Region.CORPUS_CALLOSUM):
        assert not np.any(filled & _region(region)), region
    for region in (Region.CORPUS_CALLOSUM, Region.BRAINSTEM, Region.SELLAR_REGION):
        assert np.all(midline[_region(region)]), region
    midline_regions = {
        Region.CORPUS_CALLOSUM,
        Region.BRAINSTEM,
        Region.SELLAR_REGION,
        Region.VENTRICLES,
        Region.CEREBELLUM,
    }
    for region in set(Region) - midline_regions:
        assert not np.any(midline & _region(region)), region
    assert 0 < np.sum(midline & _region(Region.VENTRICLES)) < np.sum(_region(Region.VENTRICLES))
    assert 0 < np.sum(midline & _region(Region.CEREBELLUM)) < np.sum(_region(Region.CEREBELLUM))


# A synthetic sphere (radius 8 mm) deep in the left frontal lobe of the real map.
CENTRE = (90, 175, 90)


def _sphere() -> np.ndarray:
    x, y, z = np.ogrid[:240, :240, :155]
    cx, cy, cz = CENTRE
    return np.asarray(((x - cx) ** 2 + (y - cy) ** 2 + (z - cz) ** 2 <= 64), dtype=np.uint8)


def test_sphere_starts_in_the_left_frontal_lobe() -> None:
    assert ATLAS.labels[CENTRE] == label_value(Region.FRONTAL_LOBE, Side.LEFT)


@pytest.mark.parametrize(("mirror", "side"), [(False, Hemisphere.LEFT), (True, Hemisphere.RIGHT)])
def test_left_sphere_is_left_and_its_mirror_right(mirror: bool, side: Hemisphere) -> None:
    mask = _sphere()
    if mirror:
        mask = np.flip(mask, axis=0).copy()
    facts = mask_facts(mask, np.eye(4), Scheme.BINARY)
    assert facts.side is side
    assert facts.midline_crossing is Crossing.NO
    frontal = next(r for r in facts.regions if r.region is Region.FRONTAL_LOBE)
    same, other = (frontal.right, frontal.left) if mirror else (frontal.left, frontal.right)
    assert same.status is Involvement.INVOLVED and same.fraction > 0.9
    assert other.status is Involvement.NOT_INVOLVED
    sellar = next(r for r in facts.regions if r.region is Region.SELLAR_REGION)
    assert sellar.overall.status is Involvement.NOT_INVOLVED


def test_sphere_stored_like_brats_gives_the_same_facts() -> None:
    """Stored with x and y flipped (LPS), the header turns it back: the same facts."""
    mask = _sphere()
    lps = np.flip(np.flip(mask, axis=0), axis=1).copy()
    affine = np.diag([-1.0, -1.0, 1.0, 1.0])
    affine[0, 3], affine[1, 3] = 239.0, 239.0
    assert mask_facts(lps, affine, Scheme.BINARY) == mask_facts(mask, np.eye(4), Scheme.BINARY)

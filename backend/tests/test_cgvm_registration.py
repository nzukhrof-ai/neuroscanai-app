"""Aligning a scan to the atlas (app/cgvm/registration.py, D240).

The synthetic brain is the committed SRI24 tissue map itself, moved: so the right answer is known.
MEN_00071 of the demo bundle is the real case behind D240: on the atlas grid by its header, but its
brain is tilted by about 30 degrees. It is patient data and never in the repository; that test runs
only where DEMO_BUNDLE_DIR names the bundle's folder (PowerShell, from backend/):
    $env:DEMO_BUNDLE_DIR="<folder with 2d and 3d>"; uv run pytest tests/test_cgvm_registration.py
"""

import hashlib
import os
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest
from scipy import ndimage

from app.cgvm import registration
from app.cgvm.atlas import ATLAS_DIR, TEMPLATE_FILE, load_atlas, load_template
from app.cgvm.registration import MIN_OVERLAP, Alignment, Target, align

ONE = (1.0, 1.0, 1.0)


@pytest.fixture(scope="module")
def target() -> Target:
    return Target.from_tissues(load_template())


def moved(
    target: Target, degrees: float, shift: tuple[float, float, float]
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.bool_], npt.NDArray[np.float64]]:
    """(picture, brain, the matrix atlas voxel -> scan voxel): nodded about the left-right axis."""
    a = np.radians(degrees)
    turn = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    centre = np.array([119.5, 119.5, 77.5])
    matrix = np.eye(4)
    matrix[:3, :3], matrix[:3, 3] = turn, centre - turn @ centre + shift
    back = np.linalg.inv(matrix)
    grey = ndimage.affine_transform(target.picture, back[:3, :3], back[:3, 3], order=1)
    brain = ndimage.affine_transform(
        target.brain.astype(np.uint8), back[:3, :3], back[:3, 3], order=0
    )
    return (
        np.asarray(grey, dtype=np.float32) * 900,
        np.asarray(brain > 0),
        matrix,
    )


def error_mm(found: Alignment, target: Target, matrix: npt.NDArray[np.float64]) -> float:
    points = np.argwhere(target.brain)[::4999].astype(float)
    scan = points @ matrix[:3, :3].T + matrix[:3, 3]
    back = scan @ found.to_atlas[:, :3].T + found.to_atlas[:, 3]
    return float(np.linalg.norm(back - points, axis=1).max())


def test_the_template_is_the_built_one_on_the_maps_grid() -> None:
    tissues = load_template()
    assert tissues.shape == load_atlas().shape and set(np.unique(tissues)) == {0, 1, 2, 3}
    digest = hashlib.sha256((ATLAS_DIR / TEMPLATE_FILE).read_bytes()).hexdigest()
    assert digest == "8e55283567d2f1570abfae37a3a26bcf53f939e98d26b5f2ecb57f3c315aaffe"


def test_a_tilted_brain_on_the_atlas_grid_is_noticed_and_aligned(target: Target) -> None:
    picture, brain, matrix = moved(target, 28, (2, 8, -10))
    found = align(picture, brain, ONE, on_grid=True, target=target)
    assert found.overlap_as_stored is not None and found.overlap_as_stored < MIN_OVERLAP
    assert not found.fits_as_stored
    assert found.placement is not None
    assert error_mm(found, target, matrix) < 3


def test_a_brain_that_lies_on_the_atlas_keeps_its_own_position(target: Target) -> None:
    picture, brain, _ = moved(target, 2, (1, 1, 1))
    found = align(picture, brain, ONE, on_grid=True, target=target)
    assert found.fits_as_stored and found.usable


def _alignment(**changes: float | None) -> Alignment:
    values: dict[str, float | None] = {
        "overlap": 0.94, "overlap_as_stored": None, "disagreement_mm": 1.0, "scale": 1.0, **changes
    }  # fmt: skip
    return Alignment(to_atlas=np.eye(4)[:3], **values)  # type: ignore[arg-type]


def test_a_poor_or_unstable_alignment_is_not_used() -> None:
    assert _alignment().placement is not None
    assert _alignment(overlap=0.84).placement is None
    assert _alignment(disagreement_mm=5.1).placement is None


def test_the_files_own_position_needs_to_be_about_as_good_as_the_alignment() -> None:
    assert _alignment(overlap=0.90, overlap_as_stored=0.91).fits_as_stored
    assert _alignment(overlap=0.94, overlap_as_stored=0.90).fits_as_stored
    assert not _alignment(overlap=0.94, overlap_as_stored=0.88).fits_as_stored
    assert not _alignment(overlap=0.80, overlap_as_stored=0.82).fits_as_stored
    assert not _alignment(overlap_as_stored=None).fits_as_stored  # another grid


def test_nothing_to_align_is_an_error() -> None:
    empty = np.zeros((20, 20, 20), dtype=np.float32)
    with pytest.raises(RuntimeError, match="no brain"):
        align(empty, empty > 0, ONE, on_grid=False, target=Target(empty, empty > 0))


BUNDLE = os.environ.get("DEMO_BUNDLE_DIR")
TILTED = Path(BUNDLE or ".") / "3d" / "meningioma_case_2" / "case_0000.nii.gz"  # MEN_00071


@pytest.mark.skipif(
    not BUNDLE or not TILTED.is_file(), reason="needs the demo bundle: set DEMO_BUNDLE_DIR"
)
def test_men_00071_is_on_the_grid_but_not_on_the_atlas(target: Target) -> None:
    image = nib.as_closest_canonical(nib.load(TILTED))
    t1c = np.asarray(image.dataobj, dtype=np.float32)
    assert t1c.shape == load_atlas().shape
    found = registration.align(t1c, t1c != 0, ONE, on_grid=True, target=target)
    assert not found.fits_as_stored
    assert found.placement is not None and found.overlap > 0.9
    turn = found.to_atlas[:, :3] / np.cbrt(np.linalg.det(found.to_atlas[:, :3]))
    angle = np.degrees(np.arccos((np.trace(turn) - 1) / 2))
    assert 20 < angle < 40

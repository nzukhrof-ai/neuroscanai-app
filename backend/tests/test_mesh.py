"""The 3D view's surfaces (D217): right size and place in millimetres, closed, small enough."""

import gzip
import json
import struct
from collections import Counter
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest

from app.services import mesh
from app.services.mesh import MeshError, Surface, build_mesh, surface

SPACING = (0.9, 0.9, 2.5)  # thick slices, so voxels taken for millimetres would show
SHAPE = (120, 130, 50)


def ball(
    shape: tuple[int, int, int],
    spacing: tuple[float, float, float],
    radius_mm: float,
    centre_mm: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> npt.NDArray[np.bool_]:
    """A ball at so many millimetres from the middle of the volume."""
    axes = np.ogrid[tuple(slice(0, n) for n in shape)]
    return np.asarray(
        sum(
            (((axis - (n - 1) / 2) * mm - at) ** 2)
            for axis, n, mm, at in zip(axes, shape, spacing, centre_mm, strict=True)
        )
        <= radius_mm**2
    )


def is_closed(made: Surface) -> bool:
    """Every edge is shared by exactly two triangles, which run along it in opposite directions."""
    edges = Counter((int(t[i]), int(t[(i + 1) % 3])) for t in made.triangles for i in range(3))
    return all(n == 1 and edges[(b, a)] == 1 for (a, b), n in edges.items())


def nifti(
    data: npt.NDArray[Any], spacing: tuple[float, float, float], *, known: bool = True
) -> bytes:
    image = nib.Nifti1Image(data, np.diag([*spacing, 1.0]))
    image.set_qform(image.affine, code=int(known))
    image.set_sform(image.affine, code=int(known))
    return gzip.compress(image.to_bytes(), compresslevel=1)


def read(file: bytes) -> tuple[dict[str, Any], dict[str, Surface]]:
    raw = gzip.decompress(file)
    assert raw[:4] == b"NSM1"
    (length,) = struct.unpack_from("<I", raw, 4)
    head = json.loads(raw[8 : 8 + length])
    at, parts = 8 + length, {}
    for part in head["parts"]:
        points = np.frombuffer(raw, "<i2", part["points"] * 3, at).reshape(-1, 3)
        at += -(-points.nbytes // 4) * 4
        triangles = np.frombuffer(raw, "<u4", part["triangles"] * 3, at).reshape(-1, 3)
        at += triangles.nbytes
        parts[part["name"]] = Surface((points * head["scale"]).astype(np.float32), triangles)
    assert at == len(raw)
    return head, parts


@pytest.mark.parametrize("radius", [6.0, 12.0, 25.0])
def test_a_ball_keeps_its_volume_size_and_place_in_millimetres(radius: float) -> None:
    centre = (10.0, -15.0, 20.0)
    mask = ball(SHAPE, SPACING, radius, centre)
    made = surface(mask, SPACING, 1.0)
    assert is_closed(made)
    voxels_ml = int(mask.sum()) * float(np.prod(SPACING)) / 1000
    assert made.volume_ml == pytest.approx(voxels_ml, rel=0.05)  # and positive: faces outwards
    low, high = made.points.min(axis=0), made.points.max(axis=0)
    assert (low + high) / 2 == pytest.approx(centre, abs=1.0)
    assert high - low == pytest.approx([2 * radius] * 3, abs=2.6)  # one slice


def test_the_smallest_tumors_and_one_at_the_edge_are_closed_too() -> None:
    one = np.zeros((9, 9, 9), dtype=bool)
    one[4, 4, 4] = True
    corner = np.zeros((9, 9, 9), dtype=bool)
    corner[:4, :4, :4] = True
    for mask in (one, corner):
        made = surface(mask, (1.0, 1.0, 1.0), 1.0)
        assert is_closed(made)
        assert made.volume_ml > 0
    with pytest.raises(MeshError):
        surface(np.zeros((5, 5, 5), dtype=bool), (1.0, 1.0, 1.0), 1.0)


def test_the_file_holds_core_whole_tumor_and_head() -> None:
    head = ball(SHAPE, SPACING, 50.0)
    centre = (15.0, 5.0, -10.0)
    labels = ball(SHAPE, SPACING, 14.0, centre).astype(np.uint8) * 2
    labels[ball(SHAPE, SPACING, 8.0, centre)] = 1
    image = np.where(head, 500.0, 0.0).astype(np.float32)
    header, parts = read(build_mesh(nifti(labels, SPACING), nifti(image, SPACING)))
    assert list(parts) == ["core", "edema", "outline"]
    assert header["outline"] == "head"  # not on the atlas grid
    for name, mask in (("core", labels == 1), ("edema", labels > 0), ("outline", head)):
        expected = int(mask.sum()) * float(np.prod(SPACING)) / 1000
        assert parts[name].volume_ml == pytest.approx(expected, rel=0.06), name
    # All in one place: the head round the middle, the tumor where it is.
    assert parts["outline"].points.mean(axis=0) == pytest.approx([0, 0, 0], abs=1.5)
    assert parts["core"].points.mean(axis=0) == pytest.approx(centre, abs=1.0)


def test_only_the_atlas_grid_is_called_a_brain_and_the_file_stays_small() -> None:
    shape, spacing = mesh.ATLAS_SHAPE, (1.0, 1.0, 1.0)
    # A ragged tumor: many more triangles than a ball of its size.
    rough = np.random.default_rng(1).random((20, 20, 16)) > 0.5
    labels = np.zeros(shape, dtype=np.uint8)
    labels[60:140, 60:140, 40:104] = np.kron(rough, np.ones((4, 4, 4), dtype=np.uint8))
    image = ball(shape, spacing, 70.0).astype(np.float32)
    for known, name in ((True, "brain"), (False, "head")):
        file = build_mesh(nifti(labels, spacing, known=known), nifti(image, spacing, known=known))
        assert len(gzip.decompress(file)) <= mesh.MAX_MESH_BYTES
        assert read(file)[0]["outline"] == name


def test_an_image_without_a_head_still_shows_the_tumor() -> None:
    labels = ball((30, 30, 30), (1.0, 1.0, 1.0), 6.0).astype(np.uint8)
    empty = np.zeros((30, 30, 30), dtype=np.float32)
    header, parts = read(build_mesh(nifti(labels, (1, 1, 1)), nifti(empty, (1, 1, 1))))
    assert (list(parts), header["outline"]) == (["core"], None)

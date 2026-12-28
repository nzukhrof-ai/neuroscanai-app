"""The 12-region map in SRI24 space: its label values, flags and loader (D137 to D140).

The map is built by ml/atlas/build_regions.py and committed next to this file:
- sri24_regions12.nii.gz: one label per voxel, region code x 10 + side (1 left, 2 right);
  0 = no region.
- sri24_regions12_flags.nii.gz: bit 0 = the voxel got its region from the nearest-region fill, not
  from a source label; bit 1 = the voxel is in a midline structure (corpus callosum, third and
  fourth ventricles, sellar region, brainstem, cerebellar vermis).
- regions12.json: the label table, the midline plane and where every region came from.
Both volumes are stored in RAS+ order on the 240 x 240 x 155 grid at 1 mm.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import IntEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

import nibabel as nib
import numpy as np
import numpy.typing as npt

from app.inference.contract import Region

ATLAS_DIR = Path(__file__).resolve().parent / "atlas"
MAP_FILE = "sri24_regions12.nii.gz"
FLAGS_FILE = "sri24_regions12_flags.nii.gz"
TABLE_FILE = "regions12.json"
TEMPLATE_FILE = "sri24_tissues.nii.gz"  # what scans are aligned to (registration.py, D240)

# Region codes 1..12 in the order of the app's Region list. A label value is code * 10 + side.
REGION_CODES: dict[Region, int] = {region: index + 1 for index, region in enumerate(Region)}
CODE_REGIONS: dict[int, Region] = {code: region for region, code in REGION_CODES.items()}

FLAG_FILLED = 1  # bit 0
FLAG_MIDLINE = 2  # bit 1


class Side(IntEnum):
    LEFT = 1
    RIGHT = 2


def label_value(region: Region, side: Side) -> int:
    return REGION_CODES[region] * 10 + int(side)


def split_label(value: int) -> tuple[Region, Side]:
    return CODE_REGIONS[value // 10], Side(value % 10)


ALL_LABELS: tuple[int, ...] = tuple(label_value(region, side) for region in Region for side in Side)


@dataclass(frozen=True)
class Atlas:
    """The region map on its grid, in RAS+ voxel order.

    midline_x is the midsagittal plane as a voxel coordinate along the first axis: voxels with a
    larger index are on the right, smaller on the left. It lies halfway between two voxel centres.
    """

    labels: npt.NDArray[np.uint8]
    flags: npt.NDArray[np.uint8]
    spacing_mm: tuple[float, float, float]
    midline_x: float

    def __post_init__(self) -> None:
        if self.labels.ndim != 3 or self.labels.shape != self.flags.shape:
            raise ValueError("labels and flags must be 3D volumes of the same shape")
        if any(s <= 0 for s in self.spacing_mm):
            raise ValueError("spacing must be positive")
        if not 0 < self.midline_x < self.labels.shape[0] - 1:
            raise ValueError("midline plane outside the grid")
        unknown = set(np.unique(self.labels).tolist()) - {0, *ALL_LABELS}
        if unknown:
            raise ValueError(f"unknown label values {sorted(unknown)}")

    @property
    def shape(self) -> tuple[int, int, int]:
        x, y, z = self.labels.shape
        return (x, y, z)

    @property
    def voxel_ml(self) -> float:
        sx, sy, sz = self.spacing_mm
        return sx * sy * sz / 1000.0


def read_table(directory: Path = ATLAS_DIR) -> dict[str, Any]:
    table: dict[str, Any] = json.loads((directory / TABLE_FILE).read_text(encoding="utf-8"))
    return table


def _load_volume(path: Path) -> tuple[npt.NDArray[np.uint8], npt.NDArray[np.float64]]:
    image = nib.load(path)
    if not isinstance(image, nib.Nifti1Image):
        raise ValueError(f"{path.name} is not a NIfTI-1 file")
    affine = np.asarray(image.affine, dtype=np.float64)
    if nib.aff2axcodes(affine) != ("R", "A", "S"):
        raise ValueError(f"{path.name} is not stored in RAS+ order")
    data = np.asarray(image.dataobj)
    if data.dtype != np.uint8:
        raise ValueError(f"{path.name} must be uint8")
    return data, affine


def load_template(directory: Path = ATLAS_DIR) -> npt.NDArray[np.uint8]:
    """SRI24's tissues on the map's grid: 0 outside, 1 fluid, 2 grey matter, 3 white matter."""
    tissues, affine = _load_volume(directory / TEMPLATE_FILE)
    _, map_affine = _load_volume(directory / MAP_FILE)
    if not np.allclose(affine, map_affine):
        raise ValueError("the template and the map are not on the same grid")
    return tissues


@lru_cache(maxsize=1)
def load_atlas(directory: Path = ATLAS_DIR) -> Atlas:
    """Read the committed map. Cached: the worker reads it once."""
    labels, affine = _load_volume(directory / MAP_FILE)
    flags, flags_affine = _load_volume(directory / FLAGS_FILE)
    if not np.allclose(affine, flags_affine):
        raise ValueError("map and flags are not on the same grid")
    table = read_table(directory)
    sx, sy, sz = (float(v) for v in np.linalg.norm(affine[:3, :3], axis=0))
    return Atlas(
        labels=labels,
        flags=flags,
        spacing_mm=(sx, sy, sz),
        midline_x=float(table["midline_x"]),
    )

"""After nnU-Net, before measuring: specks removed, volumes, "no tumor" (D171, D178).

numpy and scipy only (no torch), so the tests run without the models.

- Labels (Dataset501, D145): 0 background, 1 tumor core, 2 edema; the whole tumor is 1 + 2.
- Specks: every connected piece of the whole tumor (26-connected: voxels touching at a face, an
  edge or a corner belong together) under MIN_PIECE_ML is set to 0, core and edema alike.
- "No tumor": a whole tumor under MIN_TUMOR_ML after that. The classifier is then not run.
- Volumes in mL from the voxel size: the tumor core (the facts card's volume_ml, D171 answer 7)
  and the whole tumor (shown on the page beside it).
"""

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy import ndimage

CORE, EDEMA = 1, 2
LABELS = frozenset({0, CORE, EDEMA})
MIN_PIECE_ML = 0.1  # D171 answer 5
MIN_TUMOR_ML = 0.1
_TOUCHING = np.ones((3, 3, 3), dtype=bool)  # 26-connected

LabelMap = npt.NDArray[np.uint8]


@dataclass(frozen=True)
class Cleaned:
    labels: LabelMap  # the label map after the specks were removed
    pieces_removed: int
    removed_ml: float
    tumor_core_ml: float
    whole_tumor_ml: float

    @property
    def tumor_found(self) -> bool:
        return self.whole_tumor_ml >= MIN_TUMOR_ML


def voxel_ml(zooms: tuple[float, float, float]) -> float:
    return float(zooms[0]) * float(zooms[1]) * float(zooms[2]) / 1000.0


def remove_specks(
    labels: npt.NDArray[np.integer], ml_per_voxel: float, min_piece_ml: float = MIN_PIECE_ML
) -> Cleaned:
    """Raises ValueError for a map that is not 3D or holds a label other than 0, 1, 2."""
    if labels.ndim != 3:
        raise ValueError("expected a 3D label map")
    if ml_per_voxel <= 0:
        raise ValueError("the voxel volume must be positive")
    present = {int(v) for v in np.unique(labels)}
    if not present <= LABELS:
        raise ValueError(f"labels {sorted(present - LABELS)} are not tumor core (1) or edema (2)")
    out = labels.astype(np.uint8, copy=True)
    pieces, count = ndimage.label(out > 0, structure=_TOUCHING)
    removed = 0
    removed_voxels = 0
    if count:
        sizes = np.bincount(pieces.ravel(), minlength=count + 1)
        small = np.flatnonzero(sizes * ml_per_voxel < min_piece_ml)
        small = small[small > 0]  # 0 is the background, never a piece
        if small.size:
            drop = np.isin(pieces, small)
            removed, removed_voxels = int(small.size), int(drop.sum())
            out[drop] = 0
    return Cleaned(
        labels=out,
        pieces_removed=removed,
        removed_ml=removed_voxels * ml_per_voxel,
        tumor_core_ml=int((out == CORE).sum()) * ml_per_voxel,
        whole_tumor_ml=int((out > 0).sum()) * ml_per_voxel,
    )

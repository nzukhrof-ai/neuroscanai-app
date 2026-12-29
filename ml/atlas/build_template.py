"""Build the picture that scans are aligned to (D240): SRI24's tissue map, in RAS+ order.

Reads ml/atlas/raw/tissues.nii.gz (run download_sri24.py first) and writes
backend/app/cgvm/atlas/sri24_tissues.nii.gz: 0 outside, 1 fluid, 2 grey matter, 3 white matter, on
the grid of the region map. The same input always gives the same bytes.

Run from the repository root:
    uv run --project backend python ml/atlas/build_template.py
"""

import gzip
import hashlib
import sys
from pathlib import Path

import nibabel as nib
import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.cgvm.atlas import ATLAS_DIR, MAP_FILE, TEMPLATE_FILE

RAW = Path(__file__).resolve().parent / "raw" / "tissues.nii.gz"


def main() -> None:
    grid = nib.load(ATLAS_DIR / MAP_FILE)
    data = np.asarray(nib.as_closest_canonical(nib.load(RAW)).dataobj).squeeze()
    if data.shape != grid.shape or set(np.unique(data)) != {0, 1, 2, 3}:
        raise SystemExit(
            "the tissue map is not on the region map's grid, or has other labels"
        )
    image = nib.Nifti1Image(data.astype(np.uint8), grid.affine)
    packed = gzip.compress(image.to_bytes(), compresslevel=9, mtime=0)
    (ATLAS_DIR / TEMPLATE_FILE).write_bytes(packed)
    print(
        TEMPLATE_FILE, len(packed), "bytes, sha256", hashlib.sha256(packed).hexdigest()
    )


if __name__ == "__main__":
    main()

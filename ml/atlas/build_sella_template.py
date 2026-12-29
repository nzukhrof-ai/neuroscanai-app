"""Build the part of the MNI head that a scan is aligned to round the sella (D242).

Reads ml/atlas/raw/mni2009c_sym_{t1w,brain}.nii.gz (run download_sri24.py first) and writes, next to
the region map in backend/app/cgvm/atlas/:
- mni_sella_t1.nii.gz: the T1 with its skull, cut out round the sellar region, as bytes;
- mni_sella.json: where that part lies on the region map (to_atlas), its place in MNI millimetres,
  the source and the licence.

The sellar region is not drawn again here. It has one definition, the region map's (D138): this
script only finds where the MNI head lies on the region map, with the app's own alignment, and cuts
the picture round it.

Run from the repository root:
    uv run --project backend python ml/atlas/build_sella_template.py
"""

import gzip
import hashlib
import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.cgvm import registration, sella
from app.cgvm.atlas import ATLAS_DIR, load_atlas

RAW = Path(__file__).resolve().parent / "raw"
MARGIN = 3  # voxels more than the radius that is aligned
LICENCE = (
    "Copyright (C) 1993-2004 Louis Collins, McConnell Brain Imaging Centre, Montreal Neurological "
    "Institute, McGill University. Permission to use, copy, modify, and distribute this software "
    "and its documentation for any purpose and without fee is hereby granted, provided that the "
    "above copyright notice appear in all copies. The authors and McGill University make no "
    "representations about the suitability of this software for any purpose. It is provided "
    '"as is" without express or implied warranty. The authors are not responsible for any data '
    "loss, equipment damage, property loss, or injury to subjects or patients resulting from the "
    "use or misuse of this software package."
)


def main() -> None:
    image = nib.as_closest_canonical(nib.load(RAW / "mni2009c_sym_t1w.nii.gz"))
    head = np.asarray(image.dataobj, dtype=np.float32)
    mask = nib.as_closest_canonical(nib.load(RAW / "mni2009c_sym_brain.nii.gz"))
    brain = np.asarray(mask.dataobj) > 0
    found = registration.align(head, brain, (1.0, 1.0, 1.0), on_grid=False)
    print("the MNI brain on the region map:", found.as_json())
    if not found.usable:
        raise SystemExit("the MNI brain could not be aligned")
    whole = np.eye(4)
    whole[:3] = found.to_atlas

    zone = sella.zone_voxels(load_atlas())
    back = np.linalg.inv(whole)
    centre = (zone @ back[:3, :3].T + back[:3, 3]).mean(axis=0)
    reach = sella.RADIUS_MM + MARGIN
    low = np.floor(centre - reach).astype(int)
    high = np.ceil(centre + reach).astype(int) + 1
    part = head[tuple(slice(a, b) for a, b in zip(low, high, strict=True))]
    data = np.clip(np.rint(part * 255 / head.max()), 0, 255).astype(np.uint8)

    shift = np.eye(4)
    shift[:3, 3] = low
    to_atlas = (whole @ shift)[:3]
    affine = image.affine @ shift
    packed = gzip.compress(
        nib.Nifti1Image(data, affine).to_bytes(), compresslevel=9, mtime=0
    )
    (ATLAS_DIR / sella.TEMPLATE_FILE).write_bytes(packed)
    table = {
        "what": "MNI ICBM 152 nonlinear 2009c symmetric, T1 with skull, round the sella",
        "source": "https://nist.mni.mcgill.ca/?p=904 (from TemplateFlow, MNI152NLin2009cSym)",
        "licence": LICENCE,
        "changes": "cut out round the sellar region, stored as bytes, axes in RAS+ order",
        "to_atlas": [[round(float(v), 6) for v in row] for row in to_atlas],
        "first_voxel_mm": [float(v) for v in affine[:3, 3]],
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    text = json.dumps(table, indent=2) + "\n"
    (ATLAS_DIR / sella.TEMPLATE_TABLE).write_text(text, encoding="utf-8", newline="\n")
    print(sella.TEMPLATE_FILE, data.shape, len(packed), "bytes", table["sha256"])


if __name__ == "__main__":
    main()

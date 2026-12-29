"""A made-up 3D brain scan for the first analysis on a new server (deploy/tools/warmup.py).

Drawn from the brain atlas that the app ships (SRI24 tissue map): fluid, grey and white matter get the
brightness they have on a T1C and a T2, and a round "tumor" with a bright rim and an edema is added.
No patient, no real scan. It warms the models up; what they answer about it means nothing.
"""

import gzip
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
from scipy import ndimage

BACKEND = Path(__file__).resolve().parents[2] / "backend"
TISSUES = BACKEND / "app" / "cgvm" / "atlas" / "sri24_tissues.nii.gz"
CENTRE_MM = (28.0, 25.0, 25.0)  # from the middle of the brain: right, front, up
CORE_MM, EDEMA_MM = 14.0, 24.0


def draw() -> tuple[bytes, bytes]:
    """(T1C, T2) as .nii.gz, on the atlas grid, without a skull."""
    atlas = nib.load(TISSUES)
    tissue = np.asarray(atlas.dataobj)
    brain = tissue > 0
    #                    outside fluid grey  white
    t1c = np.array([0.0, 180.0, 520.0, 760.0])[tissue]
    t2 = np.array([0.0, 950.0, 560.0, 400.0])[tissue]

    middle = np.array(ndimage.center_of_mass(brain)) + CENTRE_MM
    axes = np.ogrid[tuple(slice(0, side) for side in tissue.shape)]
    away = np.sqrt(sum((axis - at) ** 2 for axis, at in zip(axes, middle, strict=True)))
    edema, core = brain & (away < EDEMA_MM), brain & (away < CORE_MM)
    t1c[edema], t2[edema] = 480.0, 900.0
    t1c[core], t2[core] = 1250.0, 760.0
    dead = away < CORE_MM * 0.45
    t1c[dead], t2[dead] = 260.0, 1000.0

    noise = np.random.default_rng(2026)
    files = []
    for picture in (t1c, t2):
        smooth = ndimage.gaussian_filter(picture, 0.8) + noise.normal(
            0, 18, picture.shape
        )
        data = np.where(brain, np.clip(smooth, 1, None), 0).astype(np.float32)
        image = nib.Nifti1Image(data, atlas.affine)
        image.set_qform(atlas.affine, code=1)
        image.set_sform(atlas.affine, code=1)
        files.append(gzip.compress(image.to_bytes(), 3))
    return files[0], files[1]


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in zip(
        ("warmup_0000.nii.gz", "warmup_0001.nii.gz"), draw(), strict=True
    ):
        (folder / name).write_bytes(data)
        print(folder / name, f"{len(data) / 1e6:.1f} MB")

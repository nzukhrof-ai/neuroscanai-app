"""Writes a few scans to try the app with: a drawn head, no patient data (CLAUDE.md).

    uv run python -m tests.make_samples <folder>

- head.png: one 2D picture.
- head-series.zip: a DICOM series (3D), with the orientation every series has.
- head-no-orientation.nii.gz: the same volume as NIfTI with both orientation codes 0 (D104).
- the same two names with "-t2": the T2 of that examination, which a 3D study needs (D193).
- blank.png: no contrast at all, which the mock model refuses as "not a brain MRI".

Choose a folder outside the repository. The sizes are chosen so that the mock model finds a tumor
in the first three (test_make_samples.py checks it).
"""

import io
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt
from PIL import Image

from tests import synthetic

SIZE_2D = 256
SHAPE_3D = (40, 120, 96)  # slices from the feet up, rows to the back, columns to the patient's left


def _ellipsoid(
    grid: tuple[npt.NDArray[np.float64], ...], radius: tuple[float, ...]
) -> npt.NDArray[np.bool_]:
    distance = sum((axis / r) ** 2 for axis, r in zip(grid, radius, strict=True))
    return np.asarray(distance <= 1.0)


def head(shape: tuple[int, int, int]) -> npt.NDArray[np.uint16]:
    """Scalp, skull, brain and two ventricles; values 0 to 900."""
    axes = [(np.arange(n) + 0.5) / n * 2 - 1 if n > 1 else np.zeros(1) for n in shape]
    z, y, x = np.meshgrid(*axes, indexing="ij")
    values = np.full(shape, 8.0)
    values[_ellipsoid((z, y, x), (0.96, 0.92, 0.84))] = 820
    values[_ellipsoid((z, y, x), (0.91, 0.87, 0.79))] = 110
    brain = _ellipsoid((z, y, x), (0.84, 0.80, 0.72))
    values[brain] = 520 + 40 * (np.sin(x * 24) * np.cos(y * 21) * np.cos(z * 15))[brain]
    values[_ellipsoid((z, y, np.abs(x) - 0.11), (0.2, 0.26, 0.06))] = 150
    return values.astype(np.uint16)


def _png(pixels: npt.NDArray[np.uint8]) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels, mode="L").save(out, format="PNG")
    return out.getvalue()


def _nifti_without_orientation(volume: npt.NDArray[np.uint16]) -> bytes:
    """The same head; axes in the order columns, rows (back to front), slices."""
    voxels = volume[:, ::-1].transpose(2, 1, 0).astype(np.float32)
    spacing = np.diag([1.1, 0.9, 2.0, 1.0])
    image = nib.Nifti1Image(voxels, spacing)
    image.set_qform(spacing, code=0)
    image.set_sform(spacing, code=0)
    return synthetic.gz(bytes(image.to_bytes()))


def _series(volume: npt.NDArray[np.uint16], series_uid: str) -> bytes:
    return synthetic.zip_of(
        [
            (
                f"{i:06d}.dcm",
                synthetic.dicom_slice(
                    index=i,
                    rows=SHAPE_3D[1],
                    columns=SHAPE_3D[2],
                    pixels=pixels,
                    series_uid=series_uid,
                ),
            )
            for i, pixels in enumerate(volume)
        ]
    )


def samples() -> dict[str, bytes]:
    flat = (head((1, SIZE_2D, SIZE_2D))[0] / 4).astype(np.uint8)
    volume = head(SHAPE_3D)
    # As on a real T2: what is dark in the T1C (fluid) is bright.
    t2 = np.where(volume > 8, 1000 - volume, 8).astype(np.uint16)
    return {
        "head.png": _png(flat),
        "head-series.zip": _series(volume, synthetic.SERIES_UID),
        "head-series-t2.zip": _series(t2, synthetic.T2_SERIES_UID),
        "head-no-orientation.nii.gz": _nifti_without_orientation(volume),
        "head-no-orientation-t2.nii.gz": _nifti_without_orientation(t2),
        "blank.png": _png(np.zeros((64, 64), dtype=np.uint8)),
    }


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in samples().items():
        (folder / name).write_bytes(content)
        print(folder / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

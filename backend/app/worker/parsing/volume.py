"""A cleaned volume and how it is written: a brand-new NIfTI-1 file with nothing but voxels and
geometry (D51).

The header is built from scratch, never copied from the upload, so text fields (descrip, aux_file,
intent_name, db_name) are empty and there are no header extensions (which can hold a whole DICOM
header). The volume is turned to the closest RAS+ orientation first, so "left" and "right" mean the
same thing in every stored scan (needed for the hemisphere in the facts card).
"""

import gzip
from dataclasses import dataclass

import nibabel as nib
import numpy as np
import numpy.typing as npt

from app.worker import limits
from app.worker.errors import ErrorCode, ParseError

FloatArray = npt.NDArray[np.float32]


@dataclass(frozen=True)
class SeriesIdentity:
    """Who and what a DICOM series belongs to, used only to check that the files of one 3D study
    belong together (D177). Read in the parsing child, compared there, then dropped: never stored,
    logged or sent to the parent. An empty string means the files do not record it."""

    patient: str  # PatientID
    study: str  # StudyInstanceUID
    series: str  # SeriesInstanceUID
    frame: str  # FrameOfReferenceUID: the scanner's coordinate system for the session


@dataclass(frozen=True)
class Volume:
    data: FloatArray  # 3D; a 2D image is a volume with one slice
    affine: npt.NDArray[np.float64]  # voxel -> RAS millimetres
    burned_in_text: bool = False
    # The file does not say which way round it is, so the affine's directions are a guess (D104).
    orientation_missing: bool = False
    identity: SeriesIdentity | None = None  # DICOM only

    @property
    def is_2d(self) -> bool:
        return 1 in self.data.shape


def check_shape(shape: tuple[int, ...]) -> tuple[int, int, int]:
    """A 3D shape within the limits, from a 2D, 3D, or 4D-with-one-time-point shape."""
    dims = [int(d) for d in shape]
    if len(dims) == 4 and dims[3] == 1:
        dims = dims[:3]
    if len(dims) == 2:
        dims = [*dims, 1]
    if len(dims) != 3 or min(dims) < 1:
        raise ParseError(ErrorCode.UNSUPPORTED_SHAPE)
    if max(dims) > limits.MAX_VOLUME_SIDE or dims[0] * dims[1] * dims[2] > limits.MAX_VOLUME_VOXELS:
        raise ParseError(ErrorCode.VOLUME_TOO_LARGE)
    return dims[0], dims[1], dims[2]


def check_affine(affine: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    affine = np.asarray(affine, dtype=np.float64)
    if affine.shape != (4, 4) or not np.all(np.isfinite(affine)):
        raise ParseError(ErrorCode.UNREADABLE)
    if abs(np.linalg.det(affine[:3, :3])) < 1e-9:
        raise ParseError(ErrorCode.UNREADABLE)
    return affine


def canonical(volume: Volume) -> tuple[FloatArray, npt.NDArray[np.float64]]:
    """The voxels (float32, no NaN or infinity) and affine in the closest RAS+ orientation: the
    first axis then runs from the patient's left to right. Stored and analysed in this form."""
    data = np.nan_to_num(np.asarray(volume.data, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    image = nib.Nifti1Image(data, check_affine(volume.affine))
    turned = nib.as_closest_canonical(image)
    return np.asarray(turned.dataobj, dtype=np.float32), np.asarray(turned.affine, np.float64)


def canonical_grid(
    shape: tuple[int, int, int], affine: npt.NDArray[np.float64]
) -> tuple[tuple[int, int, int], npt.NDArray[np.float64]]:
    """The shape and affine that `canonical` gives, without the voxels."""
    turn = nib.io_orientation(check_affine(affine))
    turned = [0, 0, 0]
    for axis, (to, _) in enumerate(turn):
        turned[int(to)] = shape[axis]
    new_affine = affine @ nib.orientations.inv_ornt_aff(turn, shape)
    return (turned[0], turned[1], turned[2]), np.asarray(new_affine, np.float64)


def nifti_gz(
    data: npt.NDArray[np.generic], affine: npt.NDArray[np.float64], *, orientation_known: bool
) -> bytes:
    """A brand-new NIfTI-1 .nii.gz: fresh header, no text, no extensions. Also used for masks.

    When the orientation is only assumed, both codes are 0, NIfTI's way to say "not known", so no
    program that opens the file shows a side as if it were recorded (D122)."""
    code = 1 if orientation_known else 0
    image = nib.Nifti1Image(data, affine)
    image.header.set_xyzt_units(xyz="mm")
    image.set_qform(affine, code=code)
    image.set_sform(affine, code=code)
    return gzip.compress(image.to_bytes(), compresslevel=6, mtime=0)

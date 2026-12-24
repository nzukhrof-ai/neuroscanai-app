"""From an upload's bytes to a clean, de-identified file. The single entry point of parsing.

PNG/JPEG -> a new greyscale PNG. DICOM, DICOM zip, NIfTI, NIfTI gz -> a new NIfTI-1 .nii.gz in RAS+
orientation. Raises ParseError with a fixed code; any other exception means the file could not be
read and is treated as unreadable by the caller.

Also hands back the clean pixels for the analyzer (app/inference), and the grid (affine) a mask
must be written on so it lines up with the stored image.

A 3D study (T1C + T2, D177) is cleaned by clean_study, which also checks that the two files belong
together: both 3D; the same patient and study where both files record them (DICOM); not the same
series or image twice; and the same voxel grid, which one shared mask needs. Files on different
grids are refused, never resampled: without registration that would be a guess.
A study may come without a T2, or with an empty one (every voxel the same): then the T2 voxels are
zeros, as nnU-Net was trained on cases without a T2, and the result carries a warning (D181).
"""

import warnings
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
import numpy.typing as npt

from app.inference.analyzer import AnalysisInput
from app.models import InputType, UploadFormat
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.archives import dicom_files_from_zip, gunzip_limited
from app.worker.parsing.dicom import volume_from_dicom
from app.worker.parsing.images import clean_image
from app.worker.parsing.nifti import read_nifti
from app.worker.parsing.volume import Volume, canonical, nifti_gz


class ImageFormat(StrEnum):
    PNG = "png"
    NIFTI_GZ = "nifti_gz"


def image_format_for(upload_format: UploadFormat) -> ImageFormat:
    """The stored clean image's format follows from the upload format alone."""
    if upload_format in (UploadFormat.PNG, UploadFormat.JPEG):
        return ImageFormat.PNG
    return ImageFormat.NIFTI_GZ


@dataclass(frozen=True)
class Cleaned:
    input_type: InputType
    burned_in_text: bool
    image_format: ImageFormat
    image: bytes
    analysis_input: AnalysisInput
    # Voxel -> millimetres for masks. A PNG/JPEG has no physical grid: identity, and the mask's
    # axes are (row, column, 1) of the stored PNG.
    affine: npt.NDArray[np.float64]
    # True for a NIfTI file or a single DICOM slice that does not record its orientation (D104).
    orientation_missing: bool = False

    @property
    def orientation_known(self) -> bool:
        """What files on this grid may claim. A PNG or JPEG never records an orientation."""
        return self.image_format is ImageFormat.NIFTI_GZ and not self.orientation_missing


def _volume(upload_format: UploadFormat, data: bytes) -> Volume:
    if upload_format is UploadFormat.DICOM:
        return volume_from_dicom([data])
    if upload_format is UploadFormat.DICOM_ZIP:
        return volume_from_dicom(dicom_files_from_zip(data))
    if upload_format is UploadFormat.NIFTI:
        return read_nifti(data)
    return read_nifti(gunzip_limited(data))


def clean_upload(upload_format: UploadFormat, data: bytes) -> Cleaned:
    # Parser libraries warn about oddities in damaged files; that is not our concern here
    # (a file is either read completely or refused).
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        if upload_format in (UploadFormat.PNG, UploadFormat.JPEG):
            # Screenshots and exported images often show names or dates: always warn (owner's
            # answer in the M3 plan review).
            expected = "PNG" if upload_format is UploadFormat.PNG else "JPEG"
            image = clean_image(data, expected_format=expected)
            pixels = image.pixels.astype(np.float32)[:, :, np.newaxis]
            return Cleaned(
                input_type=InputType.IMAGE_2D,
                burned_in_text=True,
                image_format=ImageFormat.PNG,
                image=image.png,
                analysis_input=AnalysisInput(InputType.IMAGE_2D, pixels, None),
                affine=np.eye(4),
            )
        volume = _volume(upload_format, data)
        input_type = InputType.IMAGE_2D if volume.is_2d else InputType.VOLUME_3D
        voxels, affine = canonical(volume)
        return Cleaned(
            input_type=input_type,
            burned_in_text=volume.burned_in_text,
            image_format=ImageFormat.NIFTI_GZ,
            image=nifti_gz(voxels, affine, orientation_known=not volume.orientation_missing),
            analysis_input=AnalysisInput(
                input_type, voxels, float(abs(np.linalg.det(affine[:3, :3])))
            ),
            affine=affine,
            orientation_missing=volume.orientation_missing,
        )


# Two files are on the same grid when, after turning both to RAS+, their shapes are equal and their
# affines agree to within these (mm). Files written by different tools differ in float precision.
GRID_AXIS_TOLERANCE_MM = 1e-3  # each column of the 3x3 part: one voxel step
GRID_ORIGIN_TOLERANCE_MM = 0.05

STUDY_FORMATS = frozenset({UploadFormat.DICOM_ZIP, UploadFormat.NIFTI, UploadFormat.NIFTI_GZ})


@dataclass(frozen=True)
class CleanedStudy:
    """A cleaned 3D study. The T1C is the main image: shown first, and the grid of the mask."""

    burned_in_text: bool
    orientation_missing: bool
    # True only when both files recorded patient and study, and both matched (D177). None without
    # a T2: there is nothing to match.
    match_checked: bool | None
    t1c_image: bytes
    t2_image: bytes | None  # None without a T2; an empty one is kept as uploaded
    t2_empty: bool
    t1c: AnalysisInput
    t2_voxels: npt.NDArray[np.float32]  # for the models: zeros for an empty or missing T2
    affine: npt.NDArray[np.float64]

    @property
    def orientation_known(self) -> bool:
        return not self.orientation_missing


def same_grid(
    shape_a: tuple[int, ...],
    affine_a: npt.NDArray[np.float64],
    shape_b: tuple[int, ...],
    affine_b: npt.NDArray[np.float64],
) -> bool:
    return (
        tuple(shape_a) == tuple(shape_b)
        and bool(
            np.allclose(affine_a[:3, :3], affine_b[:3, :3], rtol=0, atol=GRID_AXIS_TOLERANCE_MM)
        )
        and bool(
            np.allclose(affine_a[:3, 3], affine_b[:3, 3], rtol=0, atol=GRID_ORIGIN_TOLERANCE_MM)
        )
    )


def _study_volume(upload_format: UploadFormat, data: bytes) -> Volume:
    if upload_format not in STUDY_FORMATS:
        raise ParseError(ErrorCode.STUDY_NOT_3D)  # refused at upload already; checked again here
    volume = _volume(upload_format, data)
    if volume.is_2d:
        raise ParseError(ErrorCode.STUDY_NOT_3D)
    return volume


def _match_checked(t1c: Volume, t2: Volume) -> bool:
    """Refuses files that show they do not belong together; says whether they showed they do."""
    a, b = t1c.identity, t2.identity
    if a is None or b is None:
        return False  # a NIfTI file records no patient or study
    if a.series and a.series == b.series:
        raise ParseError(ErrorCode.STUDY_SAME_IMAGE)
    for first, second in ((a.patient, b.patient), (a.study, b.study)):
        if first and second and first != second:
            raise ParseError(ErrorCode.STUDY_MISMATCH)
    return bool(a.patient and b.patient and a.study and b.study)


def _is_empty(voxels: npt.NDArray[np.float32]) -> bool:
    return bool(voxels.size == 0 or voxels.min() == voxels.max())


def _clean_without_t2(t1c_volume: Volume) -> CleanedStudy:
    voxels, affine = canonical(t1c_volume)
    return CleanedStudy(
        burned_in_text=t1c_volume.burned_in_text,
        orientation_missing=t1c_volume.orientation_missing,
        match_checked=None,
        t1c_image=nifti_gz(voxels, affine, orientation_known=not t1c_volume.orientation_missing),
        t2_image=None,
        t2_empty=False,
        t1c=AnalysisInput(InputType.VOLUME_3D, voxels, float(abs(np.linalg.det(affine[:3, :3])))),
        t2_voxels=np.zeros(voxels.shape, dtype=np.float32),
        affine=affine,
    )


def clean_study(
    t1c: tuple[UploadFormat, bytes], t2: tuple[UploadFormat, bytes] | None
) -> CleanedStudy:
    """`t2` None: the user started the study without one (D181)."""
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore")
        t1c_volume = _study_volume(*t1c)
        if t2 is None:
            return _clean_without_t2(t1c_volume)
        t2_volume = _study_volume(*t2)
        match_checked = _match_checked(t1c_volume, t2_volume)
        if t1c_volume.orientation_missing != t2_volume.orientation_missing:
            raise ParseError(ErrorCode.STUDY_DIFFERENT_GRID)  # one grid would only be a guess
        t1c_voxels, affine = canonical(t1c_volume)
        t2_voxels, t2_affine = canonical(t2_volume)
        if not same_grid(t1c_voxels.shape, affine, t2_voxels.shape, t2_affine):
            raise ParseError(ErrorCode.STUDY_DIFFERENT_GRID)
        if np.array_equal(t1c_voxels, t2_voxels):
            raise ParseError(ErrorCode.STUDY_SAME_IMAGE)
        orientation_missing = t1c_volume.orientation_missing
        known = not orientation_missing
        t2_empty = _is_empty(t2_voxels)
        return CleanedStudy(
            burned_in_text=t1c_volume.burned_in_text or t2_volume.burned_in_text,
            orientation_missing=orientation_missing,
            match_checked=match_checked,
            t1c_image=nifti_gz(t1c_voxels, affine, orientation_known=known),
            # Written on the T1C's grid: the same within the tolerances, and then exactly one grid.
            t2_image=nifti_gz(t2_voxels, affine, orientation_known=known),
            t2_empty=t2_empty,
            t1c=AnalysisInput(
                InputType.VOLUME_3D, t1c_voxels, float(abs(np.linalg.det(affine[:3, :3])))
            ),
            t2_voxels=np.zeros_like(t2_voxels) if t2_empty else t2_voxels,
            affine=affine,
        )

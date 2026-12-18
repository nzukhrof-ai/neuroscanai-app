"""From an upload's bytes to a clean, de-identified file. The single entry point of parsing.

PNG/JPEG -> a new greyscale PNG. DICOM, DICOM zip, NIfTI, NIfTI gz -> a new NIfTI-1 .nii.gz in RAS+
orientation. Raises ParseError with a fixed code; any other exception means the file could not be
read and is treated as unreadable by the caller.

Also hands back the clean pixels for the analyzer (app/inference), and the grid (affine) a mask
must be written on so it lines up with the stored image.
"""

import warnings
from dataclasses import dataclass
from enum import StrEnum

import numpy as np
import numpy.typing as npt

from app.inference.analyzer import AnalysisInput
from app.models import InputType, UploadFormat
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

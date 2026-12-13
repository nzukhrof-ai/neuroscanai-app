"""From an upload's bytes to a clean, de-identified file. The single entry point of parsing.

PNG/JPEG -> a new greyscale PNG. DICOM, DICOM zip, NIfTI, NIfTI gz -> a new NIfTI-1 .nii.gz in RAS+
orientation. Raises ParseError with a fixed code; any other exception means the file could not be
read and is treated as unreadable by the caller.
"""

import warnings
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from app.models import InputType, UploadFormat
from app.worker.parsing.archives import dicom_files_from_zip, gunzip_limited
from app.worker.parsing.dicom import volume_from_dicom
from app.worker.parsing.images import clean_image
from app.worker.parsing.nifti import read_nifti
from app.worker.parsing.volume import Volume, to_clean_nifti_gz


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
            return Cleaned(InputType.IMAGE_2D, True, ImageFormat.PNG, image)
        volume = _volume(upload_format, data)
        return Cleaned(
            input_type=InputType.IMAGE_2D if volume.is_2d else InputType.VOLUME_3D,
            burned_in_text=volume.burned_in_text,
            image_format=ImageFormat.NIFTI_GZ,
            image=to_clean_nifti_gz(volume),
        )

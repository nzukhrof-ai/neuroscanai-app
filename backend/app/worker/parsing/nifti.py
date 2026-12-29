"""Reading a single-file NIfTI-1 or NIfTI-2 upload (.nii; .nii.gz is unpacked first).

Only the voxels and the geometry are taken; every text field and extension of the upload is left
behind (the clean file is written from scratch by volume.nifti_gz). The shape is checked
from the header before any voxel is read.

A file whose sform and qform codes are both 0 does not record its orientation. nibabel then assumes
one; the volume is marked so that no location is claimed from it (D104).
"""

import struct

import nibabel as nib
import numpy as np

from app.core.failures import is_out_of_memory
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.volume import Volume, check_affine, check_shape

_IMAGE_CLASSES: dict[int, type[nib.Nifti1Image] | type[nib.Nifti2Image]] = {
    348: nib.Nifti1Image,
    540: nib.Nifti2Image,
}


def _header_size(data: bytes) -> int:
    if len(data) < 4:
        return -1
    little, big = int(struct.unpack("<i", data[:4])[0]), int(struct.unpack(">i", data[:4])[0])
    return little if little in _IMAGE_CLASSES else big


def read_nifti(data: bytes) -> Volume:
    image_class = _IMAGE_CLASSES.get(_header_size(data))
    if image_class is None:
        raise ParseError(ErrorCode.UNREADABLE)
    try:
        image = image_class.from_bytes(data)
        shape = check_shape(tuple(image.header.get_data_shape()))
        affine = check_affine(image.affine)
        codes = (int(image.header["sform_code"]), int(image.header["qform_code"]))
        voxels = np.asarray(image.get_fdata(dtype=np.float32), dtype=np.float32)
    except ParseError:
        raise
    except Exception as exc:  # nibabel raises many kinds of errors on damaged files
        if is_out_of_memory(exc):  # says nothing about the file (D255)
            raise
        raise ParseError(ErrorCode.UNREADABLE) from exc
    if voxels.size != shape[0] * shape[1] * shape[2]:
        raise ParseError(ErrorCode.UNREADABLE)
    return Volume(data=voxels.reshape(shape), affine=affine, orientation_missing=codes == (0, 0))

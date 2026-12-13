"""Recognise an upload by its first bytes ("magic bytes"), never by its name (SECURITY.md 8).

This only looks at a fixed-size header; it does not parse the file. Reading the file properly
(and refusing a gzip that is not NIfTI, or a zip that is not a DICOM series) happens in the
worker, with time and memory limits.
"""

import struct

from app.models import UploadFormat

# Enough for every check below: DICOM's marker is at 128, NIfTI-1's at 344.
SNIFF_BYTES = 352

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_ZIP = b"PK\x03\x04"  # a zip with at least one entry (an empty zip starts PK\x05\x06)
_GZIP = b"\x1f\x8b\x08"  # gzip with the "deflate" method, the only one in use
_DICOM_PREAMBLE = 128
_DICOM_MAGIC = b"DICM"
_NIFTI1_HEADER = 348
_NIFTI1_MAGIC = b"n+1\x00"  # single-file NIfTI-1; "ni1" (header and image in two files) is refused
_NIFTI2_HEADER = 540
_NIFTI2_MAGIC = b"n+2\x00"


def _int32(data: bytes, offset: int) -> tuple[int, int]:
    """The 32-bit value at offset, read little-endian and big-endian (NIfTI allows both)."""
    chunk = data[offset : offset + 4]
    if len(chunk) < 4:
        return -1, -1
    return struct.unpack("<i", chunk)[0], struct.unpack(">i", chunk)[0]


def detect_format(head: bytes) -> UploadFormat | None:
    """The upload format from the first SNIFF_BYTES bytes, or None if it is not one we accept."""
    if head.startswith(_PNG):
        return UploadFormat.PNG
    if head.startswith(_JPEG):
        return UploadFormat.JPEG
    if head.startswith(_ZIP):
        return UploadFormat.DICOM_ZIP
    if head.startswith(_GZIP):
        return UploadFormat.NIFTI_GZ
    if head[_DICOM_PREAMBLE : _DICOM_PREAMBLE + 4] == _DICOM_MAGIC:
        return UploadFormat.DICOM
    if _NIFTI1_HEADER in _int32(head, 0) and head[344:348] == _NIFTI1_MAGIC:
        return UploadFormat.NIFTI
    if _NIFTI2_HEADER in _int32(head, 0) and head[4:8] == _NIFTI2_MAGIC:
        return UploadFormat.NIFTI
    return None


def is_2d_format(upload_format: UploadFormat) -> bool:
    return upload_format in (UploadFormat.PNG, UploadFormat.JPEG)

"""Recognising uploads by magic bytes (app.core.file_types). Synthetic headers only."""

import struct

import pytest

from app.core.file_types import SNIFF_BYTES, detect_format, is_2d_format
from app.models import UploadFormat

PNG = b"\x89PNG\r\n\x1a\n" + bytes(100)
JPEG = b"\xff\xd8\xff\xe0" + bytes(100)
ZIP = b"PK\x03\x04" + bytes(100)
GZIP = b"\x1f\x8b\x08\x00" + bytes(100)
DICOM = bytes(128) + b"DICM" + bytes(300)
NIFTI1_LE = struct.pack("<i", 348) + bytes(340) + b"n+1\x00" + bytes(8)
NIFTI1_BE = struct.pack(">i", 348) + bytes(340) + b"n+1\x00" + bytes(8)
NIFTI2 = struct.pack("<i", 540) + b"n+2\x00" + bytes(400)


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (PNG, UploadFormat.PNG),
        (JPEG, UploadFormat.JPEG),
        (ZIP, UploadFormat.DICOM_ZIP),
        (GZIP, UploadFormat.NIFTI_GZ),
        (DICOM, UploadFormat.DICOM),
        (NIFTI1_LE, UploadFormat.NIFTI),
        (NIFTI1_BE, UploadFormat.NIFTI),
        (NIFTI2, UploadFormat.NIFTI),
    ],
)
def test_accepted_formats(head: bytes, expected: UploadFormat) -> None:
    assert detect_format(head[:SNIFF_BYTES]) is expected


@pytest.mark.parametrize(
    "head",
    [
        b"",
        b"MZ\x90\x00" + bytes(400),  # Windows program
        b"\x7fELF" + bytes(400),  # Linux program
        b"%PDF-1.7\n" + bytes(400),
        b"<html><script>alert(1)</script></html>" + bytes(400),
        b"PK\x05\x06" + bytes(18),  # empty zip
        b"\x1f\x8b\x07" + bytes(100),  # gzip with an unknown method
        bytes(128) + b"DICX" + bytes(300),
        bytes(127) + b"DICM" + bytes(300),  # marker in the wrong place
        struct.pack("<i", 348) + bytes(340) + b"ni1\x00",  # two-file NIfTI (.hdr/.img)
        struct.pack("<i", 349) + bytes(340) + b"n+1\x00",  # wrong header size
        struct.pack("<i", 348) + bytes(100),  # too short for the NIfTI marker
        PNG[1:],  # one byte off
    ],
)
def test_everything_else_is_refused(head: bytes) -> None:
    assert detect_format(head[:SNIFF_BYTES]) is None


def test_names_play_no_part() -> None:
    """There is no file name argument at all: only the bytes decide."""
    assert detect_format.__code__.co_argcount == 1


def test_only_png_and_jpeg_are_2d_formats() -> None:
    assert {f for f in UploadFormat if is_2d_format(f)} == {UploadFormat.PNG, UploadFormat.JPEG}

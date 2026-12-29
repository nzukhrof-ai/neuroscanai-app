"""Compressed DICOM (D226): every accepted kind gives the pixels of its uncompressed twin, is
de-identified the same way, and cannot get past the size limits. Made-up images only."""

import gzip
import io
import struct
import zlib
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pydicom
import pytest
import SimpleITK as sitk  # noqa: N813
from pydicom import uid

from app.models import InputType, UploadFormat
from app.schemas.scans import ERROR_MESSAGES
from app.worker import limits
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing import dicom_pixels
from app.worker.parsing.clean import Cleaned, clean_upload
from app.worker.parsing.dicom_pixels import SUPPORTED
from app.worker.protocol import decode
from app.worker.sandbox import Outcome, run_sandboxed
from tests import synthetic
from tests.synthetic import IDENTIFYING, compressed_twin, encode_pixels

LOSSLESS = [
    uid.JPEGLossless,
    uid.JPEGLosslessSV1,
    uid.JPEGLSLossless,
    uid.JPEG2000Lossless,
]
LOSSY = [uid.JPEGBaseline8Bit, uid.JPEGLSNearLossless, uid.JPEG2000]
NAMES = {kind: uid.UID(kind).name for kind in [*LOSSLESS, *LOSSY]}
ROWS, COLUMNS = 40, 32


def picture(top: int, *, dtype: type = np.uint16) -> npt.NDArray[np.generic]:
    """A smooth hill with a little noise, from 0 to `top`: like a scan, not like pure noise."""
    y, x = np.mgrid[:ROWS, :COLUMNS]
    hill = np.exp(-(((y - 18) / 12) ** 2) - ((x - 14) / 9) ** 2)
    noise = np.random.default_rng(7).random((ROWS, COLUMNS))
    out: npt.NDArray[np.generic] = np.round((0.95 * hill + 0.05 * noise) * top).astype(dtype)
    return out


def file_with(pixels: npt.NDArray[np.generic], **changes: object) -> bytes:
    return synthetic.dicom_slice(rows=ROWS, columns=COLUMNS, pixels=pixels, **changes)  # type: ignore[arg-type]


def cleaned_pixels(cleaned: Cleaned) -> npt.NDArray[np.float32]:
    return np.asarray(cleaned.analysis_input.pixels, dtype=np.float32)


def refusal(blob: bytes) -> ErrorCode:
    with pytest.raises(ParseError) as refused:
        clean_upload(UploadFormat.DICOM, blob)
    return refused.value.code


def edited(blob: bytes, **tags: object) -> bytes:
    ds = pydicom.dcmread(io.BytesIO(blob))
    for name, value in tags.items():
        setattr(ds, name, value)
    out = io.BytesIO()
    pydicom.dcmwrite(out, ds, enforce_file_format=True)
    return out.getvalue()


# ---------------------------------------------------------------- the same pixels


def test_every_accepted_kind_is_tested() -> None:
    assert set(LOSSLESS) | set(LOSSY) == SUPPORTED


@pytest.mark.parametrize("bits", [8, 10, 12, 16])
@pytest.mark.parametrize("syntax", LOSSLESS, ids=NAMES.get)
def test_a_lossless_file_gives_exactly_the_pixels_of_its_twin(syntax: str, bits: int) -> None:
    plain = file_with(picture(2**bits - 1))
    twin = compressed_twin(plain, syntax, bits=bits)
    assert len(twin) < len(plain)
    expected, found = (clean_upload(UploadFormat.DICOM, f) for f in (plain, twin))
    assert np.array_equal(cleaned_pixels(expected), cleaned_pixels(found))
    assert found.image == expected.image  # the stored file, geometry included


@pytest.mark.parametrize("syntax", LOSSY, ids=NAMES.get)
def test_a_lossy_file_is_close_to_its_twin(syntax: str) -> None:
    top = 255 if syntax == uid.JPEGBaseline8Bit else 4095
    plain = file_with(picture(top))
    found = cleaned_pixels(clean_upload(UploadFormat.DICOM, compressed_twin(plain, syntax)))
    expected = cleaned_pixels(clean_upload(UploadFormat.DICOM, plain))
    difference = np.abs(found - expected)
    assert 0 < difference.max() <= 0.03 * top  # lossy, so not exactly the same
    assert difference.mean() <= 0.01 * top


@pytest.mark.parametrize("syntax", LOSSLESS, ids=NAMES.get)
def test_negative_values_and_the_rescale_come_out_right(syntax: str) -> None:
    """Values from -300 to 723 in 12 bits: as two's complement for the JPEGs, as signed numbers for
    JPEG 2000."""
    signed = (picture(1023).astype(np.int32) - 300).astype(np.int16)
    coded = signed if syntax == uid.JPEG2000Lossless else (signed & 0xFFF).astype(np.uint16)
    tags = {"PixelRepresentation": 1, "RescaleSlope": 2, "RescaleIntercept": -5}
    plain = edited(file_with(signed.view(np.uint16)), **tags)
    twin = compressed_twin(plain, syntax, data=encode_pixels(syntax, coded, 12))
    twin = edited(twin, BitsStored=12, HighBit=11)
    expected, found = (clean_upload(UploadFormat.DICOM, f) for f in (plain, twin))
    assert np.array_equal(cleaned_pixels(expected), cleaned_pixels(found))
    assert cleaned_pixels(found).min() < 0


@pytest.mark.parametrize("syntax", [*LOSSLESS, *LOSSY], ids=NAMES.get)
def test_another_reader_agrees(syntax: str, tmp_path: Path) -> None:
    """GDCM, inside SimpleITK, reads the same made-up files: they are real files of their kind."""
    top = 255 if syntax == uid.JPEGBaseline8Bit else 4095
    twin = compressed_twin(file_with(picture(top)), syntax)
    path = tmp_path / "slice.dcm"
    path.write_bytes(twin)
    theirs = np.squeeze(sitk.GetArrayFromImage(sitk.ReadImage(str(path)))).astype(np.int32)
    ds = pydicom.dcmread(io.BytesIO(twin))
    ours = dicom_pixels.decode_pixels(ds, syntax, ROWS, COLUMNS)
    assert np.abs(ours - theirs).max() <= (1 if syntax in LOSSY else 0)  # rounding when lossy


# ---------------------------------------------------------------- series, tags, sandbox


@pytest.mark.parametrize("syntax", LOSSLESS, ids=NAMES.get)
def test_a_compressed_series_is_de_identified_like_any_other(syntax: str) -> None:
    files = [compressed_twin(f, syntax) for f in synthetic.dicom_series(5)]
    assert all(value in files[0] for value in (b"SYNTHETIC", b"SYN-ID-4711"))
    found = clean_upload(UploadFormat.DICOM_ZIP, synthetic.series_zip(files))
    plain = clean_upload(UploadFormat.DICOM_ZIP, synthetic.series_zip(synthetic.dicom_series(5)))
    assert found.input_type is InputType.VOLUME_3D
    assert found.image == plain.image
    stored = gzip.decompress(found.image)
    assert [value for value in IDENTIFYING if value in stored] == []
    assert nib.Nifti1Image.from_bytes(stored).shape == (5, 6, 5)


@pytest.mark.parametrize("syntax", [*LOSSLESS, *LOSSY], ids=NAMES.get)
@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"burned_in": "YES"}, True),
        ({"sop_class": synthetic.SECONDARY_CAPTURE}, True),
        ({"image_type": ("DERIVED", "SECONDARY", "SCREEN SAVE")}, True),
        ({}, False),
    ],
)
def test_the_burned_in_text_warning_works_on_compressed_files(
    syntax: str, changes: dict[str, object], expected: bool
) -> None:
    twin = compressed_twin(file_with(picture(255), **changes), syntax)
    assert clean_upload(UploadFormat.DICOM, twin).burned_in_text is expected


def test_the_real_child_decodes_in_the_sandbox() -> None:
    twin = compressed_twin(file_with(picture(4095)), uid.JPEG2000Lossless)
    for blob, ok, code in (
        (twin, True, None),
        (synthetic.dicom_slice(compressed=True), False, ErrorCode.COMPRESSED_UNREADABLE),
    ):
        result = run_sandboxed(
            "app.worker.child",
            ["dicom", "mock-1"],
            blob,
            timeout_seconds=60,
            memory_bytes=limits.MEMORY_LIMIT_BYTES,
        )
        assert result.outcome is Outcome.FINISHED
        report, _ = decode(result.stdout)
        assert (report.ok, report.error_code) == (ok, code)


# ---------------------------------------------------------------- refused


@pytest.mark.parametrize(
    "syntax", [uid.RLELossless, uid.JPEGExtended12Bit, uid.HTJ2KLossless, uid.MPEG2MPML]
)
def test_other_kinds_of_compression_are_refused(syntax: str) -> None:
    blob = compressed_twin(file_with(picture(255)), syntax, data=b"anything")
    assert refusal(blob) is ErrorCode.COMPRESSED_DICOM
    assert "not supported" in ERROR_MESSAGES[ErrorCode.COMPRESSED_DICOM]


@pytest.mark.parametrize("syntax", [*LOSSLESS, *LOSSY], ids=NAMES.get)
def test_broken_data_is_refused_with_a_clear_message(syntax: str) -> None:
    plain = file_with(picture(255))
    good = encode_pixels(syntax, picture(255), 8 if syntax in dicom_pixels._JPEG_LOSSLESS else 16)
    other = uid.JPEGLSLossless if syntax in dicom_pixels._JPEG_2000 else uid.JPEG2000Lossless
    for bad in (
        b"\x00\x00",
        b"\xff\xd8\xff\xe0 not a real jpeg",
        good[: len(good) // 2],  # cut off: libjpeg alone would fill it up with grey
        good[:-2],
        good[2:],
        encode_pixels(other, picture(255), 16),  # another kind than the file says
        encode_pixels(syntax, picture(255)[:-1], 16 if syntax not in LOSSY else 8),  # a row short
    ):
        assert refusal(compressed_twin(plain, syntax, data=bad)) is ErrorCode.COMPRESSED_UNREADABLE
    message = ERROR_MESSAGES[ErrorCode.COMPRESSED_UNREADABLE]
    assert "could not be read" in message and "Export the series again" in message
    assert not ErrorCode.COMPRESSED_UNREADABLE.is_rejection


def test_a_stray_marker_inside_a_jpeg_is_noticed() -> None:
    for syntax in (uid.JPEGBaseline8Bit, uid.JPEGLosslessSV1):
        good = encode_pixels(syntax, picture(255), 8)
        middle = len(good) - 200
        bad = good[:middle] + b"\xff\xe5" + good[middle + 2 :]
        blob = compressed_twin(file_with(picture(255)), syntax, data=bad)
        assert refusal(blob) is ErrorCode.COMPRESSED_UNREADABLE


# ---------------------------------------------------------------- limits


def claiming(syntax: str, rows: int, columns: int) -> bytes:
    """A small compressed image whose own header claims another size."""
    data = bytearray(encode_pixels(syntax, picture(255), 8))
    if syntax in dicom_pixels._JPEG_2000:
        data[8:16] = struct.pack(">II", columns, rows)
        data[24:32] = struct.pack(">II", columns, rows)  # one tile of that size
        return bytes(data)
    marker = {uid.JPEGBaseline8Bit: b"\xff\xc0", uid.JPEGLosslessSV1: b"\xff\xc3"}
    at = data.index(marker.get(uid.UID(syntax), b"\xff\xf7"))
    data[at + 5 : at + 9] = struct.pack(">HH", rows, columns)
    return bytes(data)


@pytest.mark.parametrize(
    "syntax",
    [uid.JPEGBaseline8Bit, uid.JPEGLosslessSV1, uid.JPEGLSLossless, uid.JPEG2000Lossless],
    ids=NAMES.get,
)
def test_a_huge_size_in_the_compressed_data_never_reaches_the_decoder(
    syntax: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The decompression bomb: the DICOM header is small, the image inside says 60,000 x 60,000."""
    monkeypatch.setattr(dicom_pixels, "_decode", lambda *_: pytest.fail("decoded"))
    bomb = compressed_twin(file_with(picture(255)), syntax, data=claiming(syntax, 60_000, 60_000))
    assert refusal(bomb) is ErrorCode.COMPRESSED_UNREADABLE


def test_too_many_tiles_never_reach_the_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dicom_pixels, "_decode", lambda *_: pytest.fail("decoded"))
    monkeypatch.setattr(dicom_pixels, "_MAX_TILES", 100)
    data = bytearray(encode_pixels(uid.JPEG2000Lossless, picture(255), 8))
    data[24:32] = struct.pack(">II", 1, 1)
    blob = compressed_twin(file_with(picture(255)), uid.JPEG2000Lossless, data=bytes(data))
    assert refusal(blob) is ErrorCode.COMPRESSED_UNREADABLE


def test_the_voxel_limit_holds_before_a_slice_is_decoded(monkeypatch: pytest.MonkeyPatch) -> None:
    decoded: list[int] = []
    real = dicom_pixels._decode

    def counting(syntax: str, data: bytes) -> npt.NDArray[np.generic]:
        decoded.append(1)
        return real(syntax, data)

    monkeypatch.setattr(dicom_pixels, "_decode", counting)
    monkeypatch.setattr(limits, "MAX_VOLUME_VOXELS", 70)  # one slice is 30 voxels
    files = [compressed_twin(f, uid.JPEGLSLossless) for f in synthetic.dicom_series(4)]
    with pytest.raises(ParseError) as refused:
        clean_upload(UploadFormat.DICOM_ZIP, synthetic.series_zip(files))
    assert refused.value.code is ErrorCode.VOLUME_TOO_LARGE
    assert len(decoded) == 2


def test_a_side_over_the_limit_is_refused_before_decoding() -> None:
    twin = compressed_twin(file_with(picture(255)), uid.JPEG2000Lossless)
    big = edited(twin, Rows=limits.MAX_VOLUME_SIDE + 1)
    assert refusal(big) is ErrorCode.VOLUME_TOO_LARGE


def deflated(blob: bytes, extra: bytes = b"") -> bytes:
    """The same file, packed as a whole (deflated explicit VR little endian)."""
    ds = pydicom.dcmread(io.BytesIO(blob))
    ds.file_meta.TransferSyntaxUID = uid.DeflatedExplicitVRLittleEndian
    if extra:
        ds.add_new(0x00420011, "OB", extra)
    out = io.BytesIO()
    pydicom.dcmwrite(out, ds, enforce_file_format=True)
    return out.getvalue()


def test_a_deflated_file_is_read_but_a_deflate_bomb_is_not() -> None:
    plain = file_with(picture(4095))
    same = clean_upload(UploadFormat.DICOM, deflated(plain))
    assert same.image == clean_upload(UploadFormat.DICOM, plain).image
    bomb = deflated(plain, extra=bytes(8 * 1024**2))
    assert len(bomb) < 64 * 1024 and zlib.crc32(bomb)
    assert refusal(bomb) is ErrorCode.ARCHIVE_COMPRESSION

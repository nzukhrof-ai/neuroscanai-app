"""Synthetic scans for tests, built in code. No real patient data, ever (CLAUDE.md).

Every identifying value below is fake and easy to search for in outputs: a test that finds any of
IDENTIFYING in a stored file has found a de-identification bug.
"""

import gzip
import io
import struct
import zipfile
import zlib
from collections.abc import Sequence

import imagecodecs
import nibabel as nib
import numpy as np
import numpy.typing as npt
import pydicom
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from pydicom import uid
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.encaps import encapsulate
from pydicom.uid import UID, ExplicitVRLittleEndian, JPEGBaseline8Bit, MRImageStorage

PATIENT_NAME = "SYNTHETIC^PATIENT"
IDENTIFYING = [
    b"SYNTHETIC",
    b"SYN-ID-4711",
    b"19700101",  # birth date
    b"20240229",  # study date
    b"Synthetic General Hospital",
    b"ACC-98765",
    b"DOCTOR",
    b"1.2.826.0.1.3680043.8.498.777",  # study UID
    b"1.2.826.0.1.3680043.8.498.555",  # series UID
    b"1.2.826.0.1.3680043.8.498.556",  # the T2 series UID of a 3D study
    b"1.2.826.0.1.3680043.8.498.333",  # frame of reference UID
    b"PRIVATE-SECRET-VALUE",
    b"SYNTHPRIV",
    b"BRAIN TUMOUR STUDY",
]
SERIES_UID = "1.2.826.0.1.3680043.8.498.555"
T2_SERIES_UID = "1.2.826.0.1.3680043.8.498.556"
STUDY_UID = "1.2.826.0.1.3680043.8.498.777"
PATIENT_ID = "SYN-ID-4711"
FRAME_UID = "1.2.826.0.1.3680043.8.498.333"
SECONDARY_CAPTURE = "1.2.840.10008.5.1.4.1.1.7"


def dicom_slice(
    *,
    index: int = 0,
    z: float | None = None,
    rows: int = 6,
    columns: int = 5,
    modality: str = "MR",
    series_uid: str = SERIES_UID,
    sop_class: str = MRImageStorage,
    burned_in: str | None = None,
    image_type: Sequence[str] = ("ORIGINAL", "PRIMARY", "M"),
    geometry: bool = True,
    pixels: npt.NDArray[np.uint16] | None = None,
    frames: int | None = None,
    photometric: str = "MONOCHROME2",
    compressed: bool = False,
    with_pixels: bool = True,
    patient_id: str = PATIENT_ID,
    study_uid: str = STUDY_UID,
    frame_uid: str | None = FRAME_UID,
    value_offset: int = 0,
    description: str | None = None,
    series_date: str | None = None,
    origin: tuple[float, float] = (-10.0, -20.0),
) -> bytes:
    """One DICOM file. Pixel values are 100 + 10 * index (+ value_offset), with 999 at row 0,
    column 0."""
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = UID(sop_class)
    meta.MediaStorageSOPInstanceUID = UID(f"1.2.826.0.1.3680043.8.498.9{index:04d}")
    meta.TransferSyntaxUID = JPEGBaseline8Bit if compressed else ExplicitVRLittleEndian

    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = UID(sop_class)
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = UID(study_uid)
    if frame_uid is not None:
        ds.FrameOfReferenceUID = UID(frame_uid)
    ds.SeriesInstanceUID = UID(series_uid)
    ds.Modality = modality
    ds.PatientName = PATIENT_NAME
    ds.PatientID = patient_id
    ds.PatientBirthDate = "19700101"
    ds.StudyDate = "20240229"
    ds.InstitutionName = "Synthetic General Hospital"
    ds.ReferringPhysicianName = "DOCTOR^SYNTHETIC"
    ds.AccessionNumber = "ACC-98765"
    ds.StudyDescription = "BRAIN TUMOUR STUDY"
    ds.ImageType = list(image_type)
    if description is not None:
        ds.SpecificCharacterSet = "ISO_IR 192"
        ds.SeriesDescription = description
    if series_date is not None:
        ds.SeriesDate = series_date
    if burned_in is not None:
        ds.BurnedInAnnotation = burned_in
    block = ds.private_block(0x0011, "SYNTHPRIV", create=True)
    block.add_new(0x01, "LO", "PRIVATE-SECRET-VALUE")

    if geometry:
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [*origin, float(index * 2.0 if z is None else z)]
        ds.PixelSpacing = [0.9, 1.1]
        ds.SliceThickness = 2.0
    ds.Rows, ds.Columns = rows, columns
    ds.PhotometricInterpretation = photometric
    if photometric == "RGB":
        ds.SamplesPerPixel, ds.PlanarConfiguration = 3, 0
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 8, 8, 7
    else:
        ds.SamplesPerPixel = 1
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 16, 16, 15
    ds.PixelRepresentation = 0

    if with_pixels:
        if compressed:
            ds.PixelData = encapsulate([b"\xff\xd8\xff\xe0 not a real jpeg"])
            ds["PixelData"].VR = "OB"
        elif photometric == "RGB":
            ds.PixelData = bytes(rows * columns * 3)
        else:
            if pixels is None:
                pixels = np.full((rows, columns), 100 + 10 * index + value_offset, dtype=np.uint16)
                pixels[0, 0] = 999
            count = frames or 1
            if frames:
                ds.NumberOfFrames = frames
            ds.PixelData = np.tile(pixels, (count, 1)).astype(np.uint16).tobytes()

    out = io.BytesIO()
    pydicom.dcmwrite(out, ds, enforce_file_format=True)
    return out.getvalue()


def encode_pixels(syntax: str, pixels: npt.NDArray[np.generic], bits: int) -> bytes:
    """One image as the given transfer syntax holds it, by another program part than the one that
    reads it where there is one (tests/test_compressed_dicom.py checks these with GDCM too)."""
    if syntax == uid.JPEGBaseline8Bit:
        out = imagecodecs.jpeg8_encode(pixels.astype(np.uint8), level=98)
    elif syntax in (uid.JPEGLossless, uid.JPEGLosslessSV1):
        predictor = 1 if syntax == uid.JPEGLosslessSV1 else 4
        pixels = pixels.astype(np.uint8 if bits <= 8 else np.uint16)
        out = imagecodecs.jpeg8_encode(
            pixels, lossless=True, predictor=predictor, bitspersample=bits
        )
    elif syntax in (uid.JPEGLSLossless, uid.JPEGLSNearLossless):
        out = imagecodecs.jpegls_encode(pixels, level=0 if syntax == uid.JPEGLSLossless else 2)
    else:
        lossless = syntax == uid.JPEG2000Lossless
        out = imagecodecs.jpeg2k_encode(
            pixels, level=0 if lossless else 80, codecformat="j2k", reversible=lossless
        )
    return bytes(out)


def compressed_twin(
    blob: bytes, syntax: str, *, data: bytes | None = None, bits: int = 16
) -> bytes:
    """The same DICOM file with its pixels compressed; every tag stays. `data`: put this in place
    of the compressed image. JPEG baseline holds 8 bits, so the values must fit."""
    ds = pydicom.dcmread(io.BytesIO(blob))
    if data is None:
        data = encode_pixels(syntax, ds.pixel_array, bits)
    if syntax == uid.JPEGBaseline8Bit:
        ds.BitsAllocated, ds.BitsStored, ds.HighBit = 8, 8, 7
    ds.file_meta.TransferSyntaxUID = UID(syntax)
    ds.PixelData = encapsulate([data])
    ds["PixelData"].VR = "OB"
    out = io.BytesIO()
    pydicom.dcmwrite(out, ds, enforce_file_format=True)
    return out.getvalue()


def dicom_series(count: int = 5, **changes: object) -> list[bytes]:
    return [dicom_slice(index=i, **changes) for i in range(count)]  # type: ignore[arg-type]


def t2_series(count: int = 5, **changes: object) -> list[bytes]:
    """The T2 of the same examination as dicom_series: its own series, same patient, study and
    coordinate system, other pixel values."""
    changes = {"series_uid": T2_SERIES_UID, "value_offset": 50, **changes}
    return dicom_series(count, **changes)


def series_zip(files: list[bytes]) -> bytes:
    return zip_of([(f"{i}.dcm", f) for i, f in enumerate(files)])


def zip_of(
    entries: Sequence[tuple[str, bytes]],
    *,
    compression: int = zipfile.ZIP_DEFLATED,
    link: str | None = None,
    encrypted_flag: str | None = None,
) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=compression) as archive:
        for name, content in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = compression
            if name == link:
                info.external_attr = 0o120777 << 16  # a symbolic link
            archive.writestr(info, content)
    data = out.getvalue()
    if encrypted_flag is not None:
        data = _set_encrypted_flag(data)
    return data


def _set_encrypted_flag(data: bytes) -> bytes:
    """zipfile clears flag bits when writing, so set "encrypted" (bit 0) in the headers directly:
    general-purpose flags are at offset 6 of a local header and offset 8 of a central one."""
    patched = bytearray(data)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        start = patched.find(signature)
        while start != -1:
            patched[start + offset] |= 0x01
            start = patched.find(signature, start + 4)
    return bytes(patched)


def nifti(
    shape: tuple[int, ...] = (6, 7, 5),
    *,
    affine: npt.NDArray[np.float64] | None = None,
    version: int = 1,
    secrets: bool = True,
    codes: tuple[int, int] | None = None,
    offset: float = 0.0,
) -> bytes:
    """`codes` are the qform and sform codes; (0, 0): the orientation is not recorded.
    `offset` is added to every voxel (a T2 on the same grid: other values)."""
    data = np.arange(int(np.prod(shape)), dtype=np.float32).reshape(shape) + np.float32(offset)
    matrix = np.diag([1.0, 1.0, 2.0, 1.0]) if affine is None else affine
    image = nib.Nifti1Image(data, matrix) if version == 1 else nib.Nifti2Image(data, matrix)
    if codes is not None:
        image.set_qform(matrix, code=codes[0])
        image.set_sform(matrix, code=codes[1])
    if secrets:
        image.header["descrip"] = b"SYNTHETIC^PATIENT descrip"
        image.header["aux_file"] = b"SYN-ID-4711"
        image.header["intent_name"] = b"ACC-98765"
        image.header.extensions.append(
            nib.nifti1.Nifti1Extension(6, b"comment: SYNTHETIC^PATIENT 19700101 PRIVATE-SECRET")
        )
    return bytes(image.to_bytes())


def study_niftis(*, shape: tuple[int, ...] = (6, 7, 5), **changes: object) -> tuple[bytes, bytes]:
    """A T1C and a T2 (.nii.gz) on the same grid, with different voxel values."""
    t1c = gz(nifti(shape, **changes))  # type: ignore[arg-type]
    t2 = gz(nifti(shape, offset=1000.0, **changes))  # type: ignore[arg-type]
    return t1c, t2


def brats_volume(seed: int) -> bytes:
    """A made-up volume of the size and kind of a real BraTS file (.nii.gz): 240 x 240 x 155 voxels
    of 1 mm, whole numbers, noise inside a head-sized ellipsoid and zeros around it."""
    shape = (240, 240, 155)
    x, y, z = np.ogrid[-1:1:240j, -1:1:240j, -1:1:155j]
    inside = (x / 0.6) ** 2 + (y / 0.75) ** 2 + (z / 0.85) ** 2 < 1
    noise = np.random.default_rng(seed).normal(600, 120, shape).clip(1, 4000)
    data = np.where(inside, noise, 0).astype(np.int16)
    return gzip.compress(bytes(nib.Nifti1Image(data, np.eye(4)).to_bytes()), 1, mtime=0)


def empty_t2(shape: tuple[int, int, int] = (6, 7, 5), value: float = 0.0) -> bytes:
    """A T2 (.nii.gz) on the grid of study_niftis whose voxels all have one value (D181)."""
    image = nib.Nifti1Image.from_bytes(nifti(shape, offset=1000.0))
    flat = np.full(shape, value, dtype=np.float32)
    return gz(nib.Nifti1Image(flat, image.affine, image.header).to_bytes())


def gz(data: bytes) -> bytes:
    return gzip.compress(data, mtime=0)


def png_pixels(size: tuple[int, int] = (16, 12)) -> npt.NDArray[np.uint8]:
    """The greyscale pattern of png(): a gradient, so the mock's "no contrast" gate passes."""
    width, height = size
    rows, columns = np.mgrid[0:height, 0:width]
    pattern: npt.NDArray[np.uint8] = ((rows * 13 + columns * 7) % 256).astype(np.uint8)
    return pattern


def png(
    size: tuple[int, int] = (16, 12),
    *,
    mode: str = "L",
    metadata: bool = True,
    blank: bool = False,
) -> bytes:
    """Mode "L" is png_pixels() unless `blank` (every pixel 128); other modes are one colour."""
    if mode == "L" and not blank:
        image = Image.fromarray(png_pixels(size), mode="L")
    else:
        image = Image.new(mode, size, color=128 if mode in ("L", "I;16") else (120, 60, 30))
    out = io.BytesIO()
    if metadata:
        info = PngInfo()
        info.add_text("Author", PATIENT_NAME)
        info.add_text("Comment", "SYN-ID-4711 born 19700101")
        exif = Image.Exif()
        exif[0x010E] = "SYNTHETIC^PATIENT exif"  # ImageDescription
        image.save(out, format="PNG", pnginfo=info, exif=exif.tobytes())
    else:
        image.save(out, format="PNG")
    return out.getvalue()


def jpeg(size: tuple[int, int] = (16, 12), *, orientation: int | None = None) -> bytes:
    image = Image.new("RGB", size, color=(90, 90, 90))
    exif = Image.Exif()
    exif[0x010E] = "SYNTHETIC^PATIENT exif"
    exif[0x013B] = "DOCTOR SYNTHETIC"  # Artist
    if orientation is not None:
        exif[0x0112] = orientation
    out = io.BytesIO()
    image.save(out, format="JPEG", exif=exif.tobytes(), comment=b"SYN-ID-4711")
    return out.getvalue()


def png_header_claiming(width: int, height: int) -> bytes:
    """A PNG whose header claims a huge size; a decoder that trusted it would exhaust memory."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 100))
        + chunk(b"IEND", b"")
    )

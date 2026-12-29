"""Decoding the pixels of a compressed DICOM file (D226): JPEG baseline, JPEG lossless, JPEG-LS and
JPEG 2000. Runs in the sandboxed child, like all parsing.

The compressed data says its own size, and a decoder allocates what it says. So the size, the bit
depth and the number of channels are read from it first and must match the DICOM header, which was
checked against the limits already: a few bytes cannot unpack to gigabytes.

libjpeg fills up what is missing in damaged data without an error. A JPEG must therefore be
complete and hold no stray marker. Damage inside the data that keeps this structure is not
noticed, as in an uncompressed file.
"""

import io
import re
import struct
import zlib
from dataclasses import dataclass

import imagecodecs
import numpy as np
import numpy.typing as npt
from pydicom import uid
from pydicom.dataset import Dataset
from pydicom.encaps import generate_frames
from pydicom.filereader import _read_file_meta_info, read_preamble

from app.worker import limits
from app.worker.errors import ErrorCode, ParseError

_JPEG = frozenset({uid.JPEGBaseline8Bit})
_JPEG_LOSSLESS = frozenset({uid.JPEGLossless, uid.JPEGLosslessSV1})
_JPEG_LS = frozenset({uid.JPEGLSLossless, uid.JPEGLSNearLossless})
_JPEG_2000 = frozenset({uid.JPEG2000Lossless, uid.JPEG2000})
SUPPORTED = _JPEG | _JPEG_LOSSLESS | _JPEG_LS | _JPEG_2000

_END = b"\xff\xd9"
_CODESTREAM = b"\xff\x4f\xff\x51"  # JPEG 2000: start of codestream, then the size marker
_MAX_TILES = 4096  # of one JPEG 2000 image; real files have one or a few
# In the image data of a JPEG, 0xFF is followed by 0 (a plain 0xFF) or a restart marker.
_STRAY_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


@dataclass(frozen=True)
class _Header:
    rows: int
    columns: int
    bits: int
    channels: int


def _broken() -> ParseError:
    return ParseError(ErrorCode.COMPRESSED_UNREADABLE)


def _jpeg_header(data: bytes, frame_markers: frozenset[int]) -> tuple[_Header, int]:
    """The frame header of a JPEG or JPEG-LS image, and where its image data starts."""
    if data[:2] != b"\xff\xd8" or not data.endswith(_END):
        raise _broken()
    header: _Header | None = None
    at = 2
    while at + 4 <= len(data):
        if data[at] != 0xFF:
            raise _broken()
        marker = data[at + 1]
        if marker == 0xFF:  # a fill byte
            at += 1
            continue
        (length,) = struct.unpack(">H", data[at + 2 : at + 4])
        body = data[at + 4 : at + 2 + length]
        if length < 2 or len(body) != length - 2:
            raise _broken()
        at += 2 + length
        if marker == 0xDA:  # the image data follows
            if header is None:
                raise _broken()
            return header, at
        if marker in frame_markers:
            if header is not None or len(body) < 6:
                raise _broken()
            bits, rows, columns, channels = struct.unpack(">BHHB", body[:6])
            header = _Header(rows, columns, bits, channels)
        elif (0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC)) or marker == 0xF7:
            raise _broken()  # another kind of JPEG than the file says
    raise _broken()


def _jpeg_2000_header(data: bytes) -> _Header:
    if len(data) < 45 or not data.startswith(_CODESTREAM) or not data.endswith(_END):
        raise _broken()
    x1, y1, x0, y0, tile_w, tile_h, tile_x, tile_y, channels = struct.unpack(">8IH", data[8:42])
    if not (x0 < x1 and y0 < y1 and tile_w and tile_h and tile_x <= x0 and tile_y <= y0):
        raise _broken()
    tiles = -(-(x1 - tile_x) // tile_w) * -(-(y1 - tile_y) // tile_h)
    if tiles > _MAX_TILES or data[43:45] != b"\x01\x01":  # no subsampling
        raise _broken()
    return _Header(y1 - y0, x1 - x0, (data[42] & 0x7F) + 1, channels)


def _header(syntax: str, data: bytes) -> _Header:
    if syntax in _JPEG_2000:
        return _jpeg_2000_header(data)
    if syntax in _JPEG_LS:
        return _jpeg_header(data, frozenset({0xF7}))[0]
    lossy = syntax in _JPEG
    header, start = _jpeg_header(data, frozenset({0xC0, 0xC1} if lossy else {0xC3}))
    if (lossy and header.bits != 8) or _STRAY_MARKER.search(data, start, len(data) - 2):
        raise _broken()
    return header


def _decode(syntax: str, data: bytes) -> npt.NDArray[np.generic]:
    if syntax in _JPEG_2000:
        return np.asarray(imagecodecs.jpeg2k_decode(data, numthreads=1))
    if syntax in _JPEG_LS:
        return np.asarray(imagecodecs.jpegls_decode(data))
    return np.asarray(imagecodecs.jpeg8_decode(data))


def decode_pixels(ds: Dataset, syntax: str, rows: int, columns: int) -> npt.NDArray[np.int32]:
    """The stored values of a single-frame greyscale image, exactly as the same file has them
    uncompressed. `rows` and `columns` were checked against the limits by the caller."""
    if syntax not in SUPPORTED:
        raise ParseError(ErrorCode.COMPRESSED_DICOM)
    stored = int(ds.get("BitsStored", 0) or 0)
    if not 1 <= stored <= 16:
        raise _broken()
    try:
        frames = list(generate_frames(ds.PixelData, number_of_frames=1))
        if len(frames) != 1:
            raise _broken()
        data = bytes(frames[0]).rstrip(b"\x00")  # an odd length is filled up with a zero
        if syntax in _JPEG_2000 and not data.startswith(_CODESTREAM):
            data = data[max(data.find(_CODESTREAM), 0) :]  # some writers keep the JP2 file header
        header = _header(syntax, data)
        if (header.rows, header.columns, header.channels) != (rows, columns, 1):
            raise _broken()
        if not 1 <= header.bits <= 16:
            raise _broken()
        decoded = _decode(syntax, data)
    except (ParseError, MemoryError):
        raise
    except Exception as exc:  # the decoder's own error, or a broken encapsulation
        raise _broken() from exc
    if decoded.shape != (rows, columns) or decoded.dtype.kind not in "iu":
        raise _broken()
    # The bits as stored; negative values are written in two's complement.
    bits = min(header.bits, stored)
    values = decoded.astype(np.int32) & ((1 << bits) - 1)
    if int(ds.get("PixelRepresentation", 0) or 0) == 1:
        values = np.where(values >= 1 << (bits - 1), values - (1 << bits), values)
    return values.astype(np.int32)


def check_deflated(blob: bytes) -> None:
    """A "deflated" DICOM file is packed as a whole, and pydicom unpacks it without a limit. Refuses
    one that unpacks to more than an archive may."""
    stream = io.BytesIO(blob)
    read_preamble(stream, False)
    meta = _read_file_meta_info(stream)
    if meta.get("TransferSyntaxUID") != uid.DeflatedExplicitVRLittleEndian:
        return
    packed = blob[stream.tell() :]
    ceiling = min(limits.MAX_UNPACKED_BYTES, limits.MAX_COMPRESSION_RATIO * len(packed))
    if len(zlib.decompressobj(-zlib.MAX_WBITS).decompress(packed, ceiling + 1)) > ceiling:
        raise ParseError(ErrorCode.ARCHIVE_COMPRESSION)

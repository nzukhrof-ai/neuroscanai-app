"""Safe reading of zip (DICOM series) and gzip (.nii.gz) uploads, entirely in memory.

Nothing is ever extracted to disk, so paths in a zip are never used. They are still checked, and an
archive that tries path tricks is refused as unsafe (SECURITY.md section 8). Sizes written in the
archive can lie, so every limit is enforced on the bytes actually produced, not only on the
declared sizes.
"""

import io
import stat
import zipfile
import zlib
from collections.abc import Iterator

from app.worker import limits
from app.worker.errors import ErrorCode, ParseError

_READ_PIECE = 1024 * 1024
_DICOM_MAGIC_AT = 128
_NESTED_ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b", b"Rar!", b"7z\xbc\xaf")
_ENCRYPTED_FLAG = 0x1


def _unsafe_name(name: str) -> bool:
    if not name or "\x00" in name:
        return True
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
        return True  # absolute path or drive letter
    parts = name.replace("\\", "/").split("/")
    return ".." in parts


def _is_link(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _is_dicom(data: bytes) -> bool:
    return data[_DICOM_MAGIC_AT : _DICOM_MAGIC_AT + 4] == b"DICM"


def dicom_files_from_zip(data: bytes) -> list[bytes]:
    return [content for _, content in each_dicom_file(data)]


def each_dicom_file(data: bytes) -> Iterator[tuple[bool, bytes]]:
    """The DICOM files in a zip, one at a time, each with whether it was packed (compressed). Other
    files (README, DICOMDIR without images, __MACOSX) are skipped; an archive inside the archive is
    refused."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as exc:
        raise ParseError(ErrorCode.UNREADABLE) from exc

    with archive:
        entries = archive.infolist()
        if len(entries) > limits.MAX_ZIP_ENTRIES:
            raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE)
        if sum(e.file_size for e in entries) > limits.MAX_UNPACKED_BYTES:
            raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE)

        unpacked = 0
        for entry in entries:
            if _unsafe_name(entry.filename) or _is_link(entry):
                raise ParseError(ErrorCode.ARCHIVE_UNSAFE)
            if entry.flag_bits & _ENCRYPTED_FLAG:
                raise ParseError(ErrorCode.ARCHIVE_UNSAFE)
            if entry.is_dir():
                continue
            if entry.file_size > limits.MAX_COMPRESSION_RATIO * max(entry.compress_size, 1):
                raise ParseError(ErrorCode.ARCHIVE_UNSAFE)  # zip bomb
            content = _read_entry(archive, entry, budget=limits.MAX_UNPACKED_BYTES - unpacked)
            unpacked += len(content)
            if content.startswith(_NESTED_ARCHIVE_MAGIC):
                raise ParseError(ErrorCode.ARCHIVE_UNSAFE)
            if _is_dicom(content):
                yield entry.compress_type != zipfile.ZIP_STORED, content


def _read_entry(archive: zipfile.ZipFile, entry: zipfile.ZipInfo, *, budget: int) -> bytes:
    allowed = min(entry.file_size, budget)
    parts: list[bytes] = []
    total = 0
    try:
        with archive.open(entry) as stream:
            while piece := stream.read(_READ_PIECE):
                total += len(piece)
                if total > allowed:
                    # More than declared (a lying header) or past the archive's total budget.
                    code = (
                        ErrorCode.ARCHIVE_TOO_LARGE if total > budget else ErrorCode.ARCHIVE_UNSAFE
                    )
                    raise ParseError(code)
                parts.append(piece)
    except (zipfile.BadZipFile, NotImplementedError, OSError, EOFError, zlib.error) as exc:
        # Bad checksum, unknown compression method, damaged data.
        raise ParseError(ErrorCode.UNREADABLE) from exc
    return b"".join(parts)


def gunzip_limited(data: bytes) -> bytes:
    """A single gzip member, unpacked to at most MAX_UNPACKED_BYTES and at most
    MAX_COMPRESSION_RATIO times its packed size, or GZIP_ANY_RATIO_BYTES if that is more."""
    by_ratio = max(limits.MAX_COMPRESSION_RATIO * len(data), limits.GZIP_ANY_RATIO_BYTES)
    ceiling = min(limits.MAX_UNPACKED_BYTES, by_ratio)
    inflater = zlib.decompressobj(wbits=31)  # gzip header and checksum
    try:
        out = inflater.decompress(data, ceiling + 1)
    except zlib.error as exc:
        raise ParseError(ErrorCode.UNREADABLE) from exc
    if len(out) > ceiling:
        too_big = ceiling == limits.MAX_UNPACKED_BYTES and by_ratio > limits.MAX_UNPACKED_BYTES
        raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE if too_big else ErrorCode.ARCHIVE_UNSAFE)
    if not inflater.eof or inflater.unused_data:
        raise ParseError(ErrorCode.UNREADABLE)  # cut off, or more than one member / trailing data
    return out

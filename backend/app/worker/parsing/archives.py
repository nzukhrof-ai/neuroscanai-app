"""Safe reading of zip (DICOM series) and gzip (.nii.gz) uploads, entirely in memory.

Nothing is ever extracted to disk, so paths in a zip are never used. They are still checked, and an
archive that tries path tricks is refused as unsafe (SECURITY.md section 8). Sizes written in the
archive can lie, so every limit is enforced on the bytes actually produced, not only on the
declared sizes.
"""

import io
import re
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
_NIFTI_HEAD = 348  # the marks of both NIfTI versions are inside
_NIFTI_EXTENSION = re.compile(r"\.nii(\.gz)?$")
_SEQUENCE_AT_END = re.compile(
    r"(^|[-_. ])(\d{4}|t1c|t1ce|t1gd|t1n?|t1w|t2w?|t2f|flair|seg|mask|labels?)$"
)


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


def _check_entries(entries: list[zipfile.ZipInfo]) -> None:
    """The safety checks that need no content, over every file before any is unpacked."""
    if len(entries) > limits.MAX_ZIP_ENTRIES:
        raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE)
    if any(_unsafe_name(entry.filename) or _is_link(entry) for entry in entries):
        raise ParseError(ErrorCode.ARCHIVE_PATHS)
    if any(entry.flag_bits & _ENCRYPTED_FLAG for entry in entries):
        raise ParseError(ErrorCode.ARCHIVE_PASSWORD)
    if sum(entry.file_size for entry in entries) > limits.MAX_UNPACKED_BYTES:
        raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE)
    if any(
        entry.file_size > limits.MAX_COMPRESSION_RATIO * max(entry.compress_size, 1)
        for entry in entries
        if not entry.is_dir()
    ):
        raise ParseError(ErrorCode.ARCHIVE_COMPRESSION)  # zip bomb


def each_dicom_file(data: bytes) -> Iterator[tuple[bool, bytes]]:
    """The DICOM files in a zip, one at a time, each with whether it was packed (compressed). Other
    files (README, DICOMDIR without images, __MACOSX) are skipped. An archive inside the archive is
    refused, and so are NIfTI files: which of them belong together is not for the server to guess
    (D244)."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError) as exc:
        raise ParseError(ErrorCode.UNREADABLE) from exc

    with archive:
        entries = archive.infolist()
        _check_entries(entries)
        unpacked = 0
        any_dicom = False
        packed_nifti: list[str] = []
        plain_nifti: list[str] = []
        for entry in entries:
            if entry.is_dir():
                continue
            content = _read_entry(archive, entry, budget=limits.MAX_UNPACKED_BYTES - unpacked)
            unpacked += len(content)
            if _is_packed_nifti(content):
                packed_nifti.append(entry.filename)
            elif content.startswith(_NESTED_ARCHIVE_MAGIC):
                raise ParseError(ErrorCode.ARCHIVE_NESTED)
            elif _is_dicom(content):
                any_dicom = True
                yield entry.compress_type != zipfile.ZIP_STORED, content
            elif _is_nifti(content):
                plain_nifti.append(entry.filename)
        # Beside DICOM files an unpacked NIfTI file is skipped, like any other file.
        nifti = packed_nifti + ([] if any_dicom and not packed_nifti else plain_nifti)
        if nifti:
            several = _several_cases(nifti)
            raise ParseError(ErrorCode.SEVERAL_CASES if several else ErrorCode.ZIP_OF_NIFTI)


def _is_nifti(head: bytes) -> bool:
    return head[344:348] == b"n+1\x00" or head[4:8] == b"n+2\x00"


def _is_packed_nifti(content: bytes) -> bool:
    if not content.startswith(b"\x1f\x8b"):
        return False
    try:  # its first bytes only, however much it would unpack to
        return _is_nifti(zlib.decompressobj(wbits=31).decompress(content, _NIFTI_HEAD))
    except zlib.error:
        return False


def _several_cases(names: list[str]) -> bool:
    """Whether NIfTI files of a zip belong to more than one case, from their paths: the folders and
    the file name, without what only names the sequence ("T2/", "_0001", "-t1c"). A file name that
    names no sequence (an outline, say) says nothing about the case, so only its folders count."""
    cases: dict[tuple[str, ...], set[str]] = {}
    for name in names:
        *folders, file = name.replace("\\", "/").lower().split("/")
        stem = _NIFTI_EXTENSION.sub("", file)
        case = _SEQUENCE_AT_END.sub("", stem)
        place = tuple(folder for folder in folders if _SEQUENCE_AT_END.sub("", folder))
        cases.setdefault(place, set()).update([case] if case != stem else [])
    return len(cases) > 1 or any(len(found) > 1 for found in cases.values())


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
                        ErrorCode.ARCHIVE_TOO_LARGE
                        if total > budget
                        else ErrorCode.ARCHIVE_COMPRESSION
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
        raise ParseError(ErrorCode.ARCHIVE_TOO_LARGE if too_big else ErrorCode.ARCHIVE_COMPRESSION)
    if not inflater.eof or inflater.unused_data:
        raise ParseError(ErrorCode.UNREADABLE)  # cut off, or more than one member / trailing data
    return out

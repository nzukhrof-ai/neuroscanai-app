"""Encryption of stored files: scans, masks and the upload quarantine (SECURITY.md section 9).

Envelope encryption:
- Every file gets its own random 256-bit data key. Nothing else is ever encrypted with it.
- The data key is stored in the database only in wrapped (encrypted) form. The wrapping key is
  derived from MASTER_KEY with HKDF and its own label, and the wrapped key is bound to the file id,
  so a wrapped key copied to another row does not unwrap.
- Deleting the database row deletes the only copy of the data key: the file can then never be
  read again, even if a copy of it survives on disk or in a backup.

File format (AES-256-GCM in chunks, the "STREAM" construction):
    header: magic "NSF1" | format version (1 byte) | file id (16 bytes) | nonce prefix (7 bytes)
    then chunks: ciphertext of up to CHUNK_BYTES plaintext bytes, each with a 16-byte tag
Chunk nonce = nonce prefix | chunk number (4 bytes, big-endian) | last-chunk flag (1 byte).
The header is the associated data of every chunk. So reordered chunks fail (wrong number), a cut-off
file fails (no chunk carries the last flag where the file ends), and chunks or headers taken from
another file fail (other key, other file id). Large files are never held in memory as a whole.
"""

import os
import uuid
from collections.abc import Iterator
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.crypto import DecryptionError, FieldCipher

MAGIC = b"NSF1"
FILE_FORMAT_VERSION = 1
DATA_KEY_BYTES = 32
NONCE_PREFIX_BYTES = 7
TAG_BYTES = 16
CHUNK_BYTES = 1024 * 1024
HEADER_BYTES = len(MAGIC) + 1 + 16 + NONCE_PREFIX_BYTES
MAX_CHUNKS = 2**32  # the chunk number is 4 bytes; 4 PiB per file, far above any limit we use
_WRAP_KEY_LABEL = b"neuroscanai file-key-wrap v1"


def new_data_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


class KeyWrapper:
    """Wraps and unwraps per-file data keys with a key derived from MASTER_KEY."""

    def __init__(self, master_key: bytes) -> None:
        self._cipher = FieldCipher(master_key, label=_WRAP_KEY_LABEL)

    def wrap(self, data_key: bytes, *, file_id: uuid.UUID) -> bytes:
        if len(data_key) != DATA_KEY_BYTES:
            raise ValueError("data key must be 32 bytes")
        return self._cipher.encrypt(data_key, context=_wrap_context(file_id))

    def unwrap(self, wrapped: bytes, *, file_id: uuid.UUID) -> bytes:
        return self._cipher.decrypt(wrapped, context=_wrap_context(file_id))


def _wrap_context(file_id: uuid.UUID) -> str:
    return f"stored_files.data_key:{file_id}"


def _nonce(prefix: bytes, index: int, *, last: bool) -> bytes:
    if index >= MAX_CHUNKS:
        raise ValueError("file has too many chunks")
    return prefix + index.to_bytes(4, "big") + (b"\x01" if last else b"\x00")


class FileEncryptor:
    """Encrypts a stream into `out`. Call write() any number of times, then finish() once.

    Plaintext is buffered only up to one chunk. Without finish() the output has no last chunk
    and will not decrypt, so an interrupted upload can never be read as a complete file.
    """

    def __init__(self, out: BinaryIO, *, data_key: bytes, file_id: uuid.UUID) -> None:
        self._out = out
        self._aead = AESGCM(data_key)
        prefix = os.urandom(NONCE_PREFIX_BYTES)
        self._header = MAGIC + bytes([FILE_FORMAT_VERSION]) + file_id.bytes + prefix
        self._prefix = prefix
        self._buffer = bytearray()
        self._index = 0
        self._finished = False
        self.plaintext_bytes = 0
        out.write(self._header)

    def write(self, data: bytes) -> None:
        if self._finished:
            raise RuntimeError("encryptor already finished")
        self._buffer += data
        self.plaintext_bytes += len(data)
        # Keep at least one byte back while more may come, so the last chunk is written by
        # finish() with the last flag (it may be anywhere from 0 to CHUNK_BYTES long).
        while len(self._buffer) > CHUNK_BYTES:
            self._emit(bytes(self._buffer[:CHUNK_BYTES]), last=False)
            del self._buffer[:CHUNK_BYTES]

    def finish(self) -> None:
        if self._finished:
            raise RuntimeError("encryptor already finished")
        self._emit(bytes(self._buffer), last=True)
        self._buffer.clear()
        self._finished = True

    def _emit(self, chunk: bytes, *, last: bool) -> None:
        nonce = _nonce(self._prefix, self._index, last=last)
        self._out.write(self._aead.encrypt(nonce, chunk, self._header))
        self._index += 1


def decrypt_chunks(source: BinaryIO, *, data_key: bytes, file_id: uuid.UUID) -> Iterator[bytes]:
    """Yields the plaintext chunk by chunk. Raises DecryptionError on any change, reordering,
    truncation or appended data, and on a file that belongs to another id. Callers must not
    act on yielded data as final until the iterator is exhausted without an error."""
    header = source.read(HEADER_BYTES)
    if (
        len(header) != HEADER_BYTES
        or header[: len(MAGIC)] != MAGIC
        or header[len(MAGIC)] != FILE_FORMAT_VERSION
    ):
        raise DecryptionError("not an encrypted file of a known format")
    stored_id = header[len(MAGIC) + 1 : len(MAGIC) + 17]
    if stored_id != file_id.bytes:
        raise DecryptionError("encrypted file belongs to another file id")
    prefix = header[len(MAGIC) + 17 :]
    aead = AESGCM(data_key)
    block_size = CHUNK_BYTES + TAG_BYTES

    index = 0
    block = source.read(block_size)
    while True:
        following = source.read(block_size) if len(block) == block_size else b""
        last = following == b""
        if len(block) < TAG_BYTES:
            raise DecryptionError("encrypted file is cut off")
        try:
            yield aead.decrypt(_nonce(prefix, index, last=last), block, header)
        except InvalidTag as exc:
            raise DecryptionError("encrypted file failed its integrity check") from exc
        if last:
            return
        index += 1
        block = following

"""File encryption: per-file data keys, wrapped keys, chunked AES-256-GCM (app.core.file_crypto)."""

import io
import os
import uuid

import pytest

from app.core.crypto import DecryptionError
from app.core.file_crypto import (
    CHUNK_BYTES,
    HEADER_BYTES,
    TAG_BYTES,
    FileEncryptor,
    KeyWrapper,
    decrypt_chunks,
    new_data_key,
)

MASTER = bytes(range(32))
BLOCK = CHUNK_BYTES + TAG_BYTES


def _encrypt(data: bytes, *, key: bytes, file_id: uuid.UUID, piece: int = 65536) -> bytes:
    out = io.BytesIO()
    encryptor = FileEncryptor(out, data_key=key, file_id=file_id)
    for start in range(0, len(data), piece):
        encryptor.write(data[start : start + piece])
    encryptor.finish()
    return out.getvalue()


def _decrypt(blob: bytes, *, key: bytes, file_id: uuid.UUID) -> bytes:
    return b"".join(decrypt_chunks(io.BytesIO(blob), data_key=key, file_id=file_id))


SIZES = [0, 1, CHUNK_BYTES - 1, CHUNK_BYTES, CHUNK_BYTES + 1, 2 * CHUNK_BYTES, 2 * CHUNK_BYTES + 5]


@pytest.mark.parametrize("size", SIZES)
def test_round_trip_at_chunk_boundaries(size: int) -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    data = os.urandom(size)
    blob = _encrypt(data, key=key, file_id=file_id)
    expected_chunks = max(1, -(-size // CHUNK_BYTES))
    assert len(blob) == HEADER_BYTES + size + expected_chunks * TAG_BYTES
    assert _decrypt(blob, key=key, file_id=file_id) == data


def test_ciphertext_hides_the_plaintext_and_differs_each_time() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    data = b"PATIENT^SYNTHETIC " * 1000
    first = _encrypt(data, key=key, file_id=file_id)
    second = _encrypt(data, key=key, file_id=file_id)
    assert b"PATIENT" not in first
    assert first != second  # random nonce prefix per file


def test_any_changed_byte_is_refused() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    blob = _encrypt(os.urandom(300), key=key, file_id=file_id)
    for position in range(len(blob)):
        damaged = bytearray(blob)
        damaged[position] ^= 0x01
        with pytest.raises(DecryptionError):
            _decrypt(bytes(damaged), key=key, file_id=file_id)


def test_swapped_chunks_are_refused() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    blob = _encrypt(os.urandom(2 * CHUNK_BYTES + 10), key=key, file_id=file_id)
    header, first, second, rest = (
        blob[:HEADER_BYTES],
        blob[HEADER_BYTES : HEADER_BYTES + BLOCK],
        blob[HEADER_BYTES + BLOCK : HEADER_BYTES + 2 * BLOCK],
        blob[HEADER_BYTES + 2 * BLOCK :],
    )
    with pytest.raises(DecryptionError):
        _decrypt(header + second + first + rest, key=key, file_id=file_id)


@pytest.mark.parametrize(
    "cut",
    [
        HEADER_BYTES + BLOCK,  # exactly at a chunk boundary: the first chunk is not the last
        HEADER_BYTES + BLOCK + 7,  # inside the last chunk
        HEADER_BYTES + 5,  # inside the first chunk's tag area
        HEADER_BYTES,  # header only
        10,  # inside the header
    ],
)
def test_cut_off_files_are_refused(cut: int) -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    blob = _encrypt(os.urandom(CHUNK_BYTES + 100), key=key, file_id=file_id)
    with pytest.raises(DecryptionError):
        _decrypt(blob[:cut], key=key, file_id=file_id)


def test_appended_data_is_refused() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    blob = _encrypt(os.urandom(500), key=key, file_id=file_id)
    with pytest.raises(DecryptionError):
        _decrypt(blob + os.urandom(BLOCK), key=key, file_id=file_id)


def test_an_unfinished_file_never_decrypts() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    out = io.BytesIO()
    encryptor = FileEncryptor(out, data_key=key, file_id=file_id)
    encryptor.write(os.urandom(2 * CHUNK_BYTES + 3))  # no finish(): an interrupted upload
    with pytest.raises(DecryptionError):
        _decrypt(out.getvalue(), key=key, file_id=file_id)


def test_wrong_key_or_other_file_id_is_refused() -> None:
    key, file_id = new_data_key(), uuid.uuid4()
    blob = _encrypt(b"scan bytes", key=key, file_id=file_id)
    with pytest.raises(DecryptionError):
        _decrypt(blob, key=new_data_key(), file_id=file_id)
    with pytest.raises(DecryptionError):
        _decrypt(blob, key=key, file_id=uuid.uuid4())


def test_header_moved_to_another_file_is_refused() -> None:
    key, first_id, second_id = new_data_key(), uuid.uuid4(), uuid.uuid4()
    first = _encrypt(b"first scan", key=key, file_id=first_id)
    second = _encrypt(b"second scan", key=key, file_id=second_id)
    spliced = first[:HEADER_BYTES] + second[HEADER_BYTES:]
    with pytest.raises(DecryptionError):
        _decrypt(spliced, key=key, file_id=first_id)


def test_finish_twice_or_write_after_finish_is_an_error() -> None:
    encryptor = FileEncryptor(io.BytesIO(), data_key=new_data_key(), file_id=uuid.uuid4())
    encryptor.finish()
    with pytest.raises(RuntimeError):
        encryptor.finish()
    with pytest.raises(RuntimeError):
        encryptor.write(b"x")


def test_every_file_gets_a_different_data_key() -> None:
    assert len({new_data_key() for _ in range(100)}) == 100


def test_wrapped_key_round_trip_and_binding() -> None:
    wrapper = KeyWrapper(MASTER)
    key, file_id = new_data_key(), uuid.uuid4()
    wrapped = wrapper.wrap(key, file_id=file_id)
    assert key not in wrapped
    assert wrapper.unwrap(wrapped, file_id=file_id) == key
    with pytest.raises(DecryptionError):  # copied to another file's row
        wrapper.unwrap(wrapped, file_id=uuid.uuid4())
    with pytest.raises(DecryptionError):  # another master key
        KeyWrapper(os.urandom(32)).unwrap(wrapped, file_id=file_id)


def test_wrapping_key_differs_from_the_field_encryption_key() -> None:
    """A wrapped data key must not decrypt as a database field, and the other way round."""
    from app.core.crypto import FieldCipher

    file_id = uuid.uuid4()
    context = f"stored_files.data_key:{file_id}"
    field_blob = FieldCipher(MASTER).encrypt(new_data_key(), context=context)
    with pytest.raises(DecryptionError):
        KeyWrapper(MASTER).unwrap(field_blob, file_id=file_id)


def test_wrap_refuses_keys_of_the_wrong_length() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        KeyWrapper(MASTER).wrap(bytes(16), file_id=uuid.uuid4())

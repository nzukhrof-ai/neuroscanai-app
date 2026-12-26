"""Encrypted file storage under STORAGE_DIR (envelope encryption, app.core.file_crypto).

Files are named by a random id only (`<storage>/<first two hex digits>/<id>.enc`); a name that
came from a user is never part of a path (SECURITY.md section 6). Plaintext never touches the
disk here: data is encrypted chunk by chunk as it is written.

A file is written as `<id>.part` and renamed to `<id>.enc` only after its last chunk, so a crash
halfway leaves a `.part` file, never a file that looks complete. If the database transaction that
holds the new row is rolled back, the file stays on disk without a key, so it can never be read;
the worker's cleanup removes such orphans (M3 commit 3).
"""

import logging
import os
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.file_crypto import FileEncryptor, KeyWrapper, decrypt_chunks, new_data_key
from app.models import DEFAULT_SEQUENCE, FileKind, MriSequence, StoredFile, UploadFormat

logger = logging.getLogger(__name__)

ENCRYPTED_SUFFIX = ".enc"
PARTIAL_SUFFIX = ".part"


class FileTooLargeError(Exception):
    """The plaintext is larger than the caller allowed."""


class FileWriter:
    """Handed out by FileStore.create(); `stored` is set once the file is complete."""

    def __init__(self, encryptor: FileEncryptor) -> None:
        self._encryptor = encryptor
        self.stored: StoredFile | None = None

    def write(self, data: bytes) -> None:
        self._encryptor.write(data)

    @property
    def bytes_written(self) -> int:
        return self._encryptor.plaintext_bytes


class FileStore:
    def __init__(self, root: Path, master_key: bytes) -> None:
        self.root = root
        self._keys = KeyWrapper(master_key)

    def path_for(self, file_id: uuid.UUID) -> Path:
        name = file_id.hex
        return self.root / name[:2] / f"{name}{ENCRYPTED_SUFFIX}"

    @contextmanager
    def create(
        self,
        db: Session,
        *,
        owner_id: uuid.UUID,
        scan_id: uuid.UUID,
        kind: FileKind,
        file_id: uuid.UUID | None = None,
        sequence: MriSequence | None = None,
        upload_format: UploadFormat | None = None,
        series_number: int | None = None,
    ) -> Iterator[FileWriter]:
        """Write a new encrypted file. On leaving the block without an error the file is
        complete, renamed into place, and its row (with the wrapped key) is added to `db`.
        On an error the partial file is deleted and nothing is added. `file_id` lets the caller
        name the file in advance (a new random id from uuid4); by default one is made here.
        An image without a `sequence` gets DEFAULT_SEQUENCE. `upload_format` is for quarantine
        files only (the database refuses it on any other kind), and so is `series_number`."""
        if kind is FileKind.IMAGE and sequence is None:
            sequence = DEFAULT_SEQUENCE
        file_id = file_id or uuid.uuid4()
        data_key = new_data_key()
        final = self.path_for(file_id)
        partial = final.with_suffix(PARTIAL_SUFFIX)
        final.parent.mkdir(parents=True, exist_ok=True)
        try:
            with partial.open("xb") as out:
                encryptor = FileEncryptor(out, data_key=data_key, file_id=file_id)
                writer = FileWriter(encryptor)
                yield writer
                encryptor.finish()
                out.flush()
                os.fsync(out.fileno())
            os.replace(partial, final)
        except BaseException:
            with suppress(FileNotFoundError):
                partial.unlink()
            raise
        stored = StoredFile(
            id=file_id,
            owner_id=owner_id,
            scan_id=scan_id,
            kind=kind,
            sequence=sequence,
            upload_format=upload_format,
            series_number=series_number,
            wrapped_key=self._keys.wrap(data_key, file_id=file_id),
            plaintext_bytes=encryptor.plaintext_bytes,
        )
        db.add(stored)
        db.flush()
        writer.stored = stored

    def read_chunks(self, stored: StoredFile) -> Iterator[bytes]:
        """Plaintext chunk by chunk. Raises app.core.crypto.DecryptionError if the file or its
        key was changed, swapped or cut off; only a fully read file is known to be intact."""
        data_key = self._keys.unwrap(stored.wrapped_key, file_id=stored.id)
        with self.path_for(stored.id).open("rb") as source:
            yield from decrypt_chunks(source, data_key=data_key, file_id=stored.id)

    def read_all(self, stored: StoredFile, *, max_bytes: int) -> bytes:
        """The whole plaintext, refused if it is larger than `max_bytes`."""
        if stored.plaintext_bytes > max_bytes:
            raise FileTooLargeError
        parts: list[bytes] = []
        total = 0
        for chunk in self.read_chunks(stored):
            total += len(chunk)
            if total > max_bytes:  # the row's size could be wrong; never trust it alone
                raise FileTooLargeError
            parts.append(chunk)
        return b"".join(parts)

    def remove_from_disk(self, file_ids: Iterable[uuid.UUID]) -> None:
        """For files whose rows, and with them their keys, are already deleted and committed. A
        file that cannot be removed now (on Windows: one being downloaded) is unreadable without
        its key, and the worker's cleanup removes it later."""
        for file_id in file_ids:
            try:
                self.path_for(file_id).unlink(missing_ok=True)
            except OSError:
                logger.warning("file %s could not be removed yet; its key is gone", file_id)

    def delete(self, db: Session, stored: StoredFile) -> None:
        """Deletes the row first: that destroys the only copy of the data key, so the file is
        unreadable even if removing it from disk fails."""
        path = self.path_for(stored.id)
        db.delete(stored)
        db.flush()
        with suppress(FileNotFoundError):
            path.unlink()

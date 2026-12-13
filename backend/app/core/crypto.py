"""Encryption of single database fields, such as TOTP secrets (SECURITY.md section 9).

AES-256-GCM. The key is derived from MASTER_KEY (from .env, never the database or the repo) with
HKDF-SHA256 and a purpose label, so one key never serves two jobs; file encryption in M3 derives
its own key from the same MASTER_KEY.

Stored value: format version (1 byte) | nonce (12 random bytes) | ciphertext with 16-byte tag.
Every value is bound to a context such as "users.totp_secret:<user id>" (GCM associated data):
a value copied into another row or column does not decrypt, it fails like a tampered one.
"""

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MASTER_KEY_BYTES = 32
NONCE_BYTES = 12
FORMAT_VERSION = 1
_FIELD_KEY_LABEL = b"neuroscanai field-encryption v1"


class DecryptionError(Exception):
    """The value was changed, belongs to another context, or was made with another key."""


def decode_master_key(value: str) -> bytes:
    """MASTER_KEY is 32 random bytes written as URL-safe base64 (44 characters)."""
    try:
        raw = base64.urlsafe_b64decode(value.strip().encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ValueError("MASTER_KEY is not valid base64") from exc
    if len(raw) != MASTER_KEY_BYTES:
        raise ValueError(f"MASTER_KEY must be {MASTER_KEY_BYTES} bytes, got {len(raw)}")
    return raw


def derive_key(master_key: bytes, label: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label).derive(master_key)


class FieldCipher:
    """`label` picks the derived key: one label per purpose (fields here, file keys in
    app.core.file_crypto), so a value made for one purpose never decrypts as another."""

    def __init__(self, master_key: bytes, *, label: bytes = _FIELD_KEY_LABEL) -> None:
        if len(master_key) != MASTER_KEY_BYTES:
            raise ValueError("master key must be 32 bytes")
        self._aead = AESGCM(derive_key(master_key, label))

    def encrypt(self, plaintext: bytes, *, context: str) -> bytes:
        nonce = os.urandom(NONCE_BYTES)  # random per value; never reused with this key
        sealed = self._aead.encrypt(nonce, plaintext, context.encode("utf-8"))
        return bytes([FORMAT_VERSION]) + nonce + sealed

    def decrypt(self, blob: bytes, *, context: str) -> bytes:
        if len(blob) < 1 + NONCE_BYTES + 16 or blob[0] != FORMAT_VERSION:
            raise DecryptionError("unknown or damaged encrypted value")
        nonce, sealed = blob[1 : 1 + NONCE_BYTES], blob[1 + NONCE_BYTES :]
        try:
            return self._aead.decrypt(nonce, sealed, context.encode("utf-8"))
        except InvalidTag as exc:
            raise DecryptionError("encrypted value failed its integrity check") from exc

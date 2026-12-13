"""Field encryption (AES-256-GCM, key derived from MASTER_KEY) and the MASTER_KEY setting."""

import base64
import os

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.crypto import (
    FORMAT_VERSION,
    DecryptionError,
    FieldCipher,
    decode_master_key,
)
from tests.conftest import TEST_ENV

KEY = bytes(range(32))
CONTEXT = "users.totp_secret:00000000-0000-0000-0000-000000000001"


def test_round_trip() -> None:
    cipher = FieldCipher(KEY)
    blob = cipher.encrypt(b"JBSWY3DPEHPK3PXP", context=CONTEXT)
    assert cipher.decrypt(blob, context=CONTEXT) == b"JBSWY3DPEHPK3PXP"


def test_stored_value_does_not_contain_the_plaintext_and_differs_each_time() -> None:
    cipher = FieldCipher(KEY)
    first = cipher.encrypt(b"JBSWY3DPEHPK3PXP", context=CONTEXT)
    second = cipher.encrypt(b"JBSWY3DPEHPK3PXP", context=CONTEXT)
    assert b"JBSWY3DPEHPK3PXP" not in first
    assert first != second  # random nonce per value
    assert first[0] == FORMAT_VERSION
    assert len(first) == 1 + 12 + 16 + 16  # version, nonce, 16-byte text, tag


def test_any_changed_byte_is_refused() -> None:
    cipher = FieldCipher(KEY)
    blob = cipher.encrypt(b"secret value", context=CONTEXT)
    for position in range(1, len(blob)):
        damaged = bytearray(blob)
        damaged[position] ^= 0x01
        with pytest.raises(DecryptionError):
            cipher.decrypt(bytes(damaged), context=CONTEXT)


def test_value_copied_to_another_row_does_not_decrypt() -> None:
    cipher = FieldCipher(KEY)
    blob = cipher.encrypt(b"secret value", context=CONTEXT)
    with pytest.raises(DecryptionError):
        cipher.decrypt(blob, context="users.totp_secret:00000000-0000-0000-0000-000000000002")


def test_other_master_key_cannot_decrypt() -> None:
    blob = FieldCipher(KEY).encrypt(b"secret value", context=CONTEXT)
    with pytest.raises(DecryptionError):
        FieldCipher(os.urandom(32)).decrypt(blob, context=CONTEXT)


@pytest.mark.parametrize("blob", [b"", b"\x01", b"\x02" + bytes(40), bytes(40)])
def test_unknown_or_short_values_are_refused(blob: bytes) -> None:
    with pytest.raises(DecryptionError):
        FieldCipher(KEY).decrypt(blob, context=CONTEXT)


def test_master_key_must_be_32_bytes_of_base64() -> None:
    assert decode_master_key(base64.urlsafe_b64encode(KEY).decode()) == KEY
    for bad in ["not base64 at all!", base64.urlsafe_b64encode(bytes(16)).decode(), ""]:
        with pytest.raises(ValueError, match="MASTER_KEY"):
            decode_master_key(bad)


def test_settings_refuse_missing_example_or_malformed_master_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key, value in TEST_ENV.items():
        monkeypatch.setenv(key, value)
    assert Settings(_env_file=None).master_key_bytes == KEY

    for bad in ["change-me-master-key", "short", base64.urlsafe_b64encode(bytes(31)).decode()]:
        monkeypatch.setenv("MASTER_KEY", bad)
        with pytest.raises(ValidationError, match="MASTER_KEY"):
            Settings(_env_file=None)

    monkeypatch.delenv("MASTER_KEY")
    with pytest.raises(ValidationError, match="master_key"):
        Settings(_env_file=None)


def test_master_key_never_appears_in_settings_output(settings: Settings) -> None:
    assert TEST_ENV["MASTER_KEY"] not in repr(settings)
    assert TEST_ENV["MASTER_KEY"] not in str(settings.model_dump())

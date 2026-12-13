"""Authenticator-app codes (RFC 6238) and recovery codes, without the database."""

import base64
import re

import pytest

from app.core import totp

# RFC 6238 appendix B: the SHA-1 test secret is the ASCII bytes "12345678901234567890".
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
T0 = 1_800_000_000.0  # a fixed moment, exactly on a step boundary


def test_rfc_6238_test_vector() -> None:
    # At 59 s the 8-digit code is 94287082; the 6-digit code is its last six digits.
    assert totp.code_at_step(RFC_SECRET, 59 // 30) == "287082"


def test_current_and_neighbouring_steps_are_accepted() -> None:
    step = totp.current_step(T0)
    for offset in (-1, 0, 1):
        code = totp.code_at_step(RFC_SECRET, step + offset)
        assert totp.matching_step(RFC_SECRET, code, last_used_step=None, now=T0) == step + offset


def test_codes_two_steps_away_are_refused() -> None:
    step = totp.current_step(T0)
    for offset in (-2, 2):
        code = totp.code_at_step(RFC_SECRET, step + offset)
        assert totp.matching_step(RFC_SECRET, code, last_used_step=None, now=T0) is None


def test_used_or_older_step_is_refused() -> None:
    step = totp.current_step(T0)
    code = totp.code_at_step(RFC_SECRET, step)
    assert totp.matching_step(RFC_SECRET, code, last_used_step=step, now=T0) is None
    assert totp.matching_step(RFC_SECRET, code, last_used_step=step + 1, now=T0) is None
    assert totp.matching_step(RFC_SECRET, code, last_used_step=step - 1, now=T0) == step


@pytest.mark.parametrize("code", ["", "12345", "1234567", "12345a", "abcdef", " 12345"])
def test_malformed_codes_are_refused(code: str) -> None:
    assert totp.matching_step(RFC_SECRET, code, last_used_step=None, now=T0) is None


def test_new_secret_is_160_bits_of_base32() -> None:
    secret = totp.new_secret()
    assert len(base64.b32decode(secret)) == 20
    assert secret != totp.new_secret()


def test_provisioning_uri_names_the_issuer_and_account() -> None:
    uri = totp.provisioning_uri(RFC_SECRET, "clinician@example.com")
    assert uri.startswith("otpauth://totp/NeuroScanAI:clinician%40example.com?")
    assert f"secret={RFC_SECRET}" in uri
    assert "issuer=NeuroScanAI" in uri


def test_recovery_codes_are_ten_unique_codes_in_the_shown_format() -> None:
    codes = totp.new_recovery_codes()
    assert len(codes) == 10
    assert len(set(codes)) == 10
    for code in codes:
        assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{4}){3}", code)


def test_recovery_code_typing_variants_are_the_same_code() -> None:
    expected = "ABCD2345EFGH6789"
    for typed in ["ABCD-2345-EFGH-6789", "abcd-2345-efgh-6789", "abcd 2345 efgh 6789", expected]:
        assert totp.normalize_recovery_code(typed) == expected
    assert totp.hash_recovery_code(expected) == totp.hash_recovery_code(
        totp.normalize_recovery_code("abcd2345efgh6789") or ""
    )


@pytest.mark.parametrize(
    "typed", ["ABCD-2345-EFGH-678", "ABCD-2345-EFGH-67890", "IOLU-2345-EFGH-6789", "123456"]
)
def test_impossible_recovery_codes_are_refused(typed: str) -> None:
    assert totp.normalize_recovery_code(typed) is None

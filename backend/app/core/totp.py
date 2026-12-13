"""Authenticator-app codes (TOTP, RFC 6238) and recovery codes. Pure functions, no database.

TOTP: SHA-1, 6 digits, 30-second steps; the defaults every authenticator app supports.
A code from one step before or after the current one is accepted (clock drift), and a step that
was already used, or an older one, is refused, so a code seen over someone's shoulder cannot be
used again.

Recovery codes: 16 characters from a 32-letter alphabet without look-alikes (80 random bits),
shown as XXXX-XXXX-XXXX-XXXX. Spaces, hyphens and case do not matter when typed in.
"""

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable

import pyotp

ISSUER = "NeuroScanAI"
STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1
SECRET_BYTES = 20  # 160 bits, as RFC 4226 recommends

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 16
# Crockford-style base32: no I, L, O, U, so 1/I/L and 0/O cannot be confused.
_RECOVERY_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

# The clock; tests replace it to move between 30-second steps without waiting.
_now: Callable[[], float] = time.time


def new_secret() -> str:
    return pyotp.random_base32(length=SECRET_BYTES * 8 // 5)


def provisioning_uri(secret: str, email: str) -> str:
    """The otpauth:// link the QR code encodes."""
    return pyotp.TOTP(secret, digits=DIGITS, interval=STEP_SECONDS).provisioning_uri(
        name=email, issuer_name=ISSUER
    )


def current_step(now: float | None = None) -> int:
    return int((_now() if now is None else now) // STEP_SECONDS)


def code_at_step(secret: str, step: int) -> str:
    return pyotp.TOTP(secret, digits=DIGITS, interval=STEP_SECONDS).at(step * STEP_SECONDS)


def matching_step(
    secret: str, code: str, *, last_used_step: int | None, now: float | None = None
) -> int | None:
    """The time step the code belongs to, or None if it is wrong, too old or already used."""
    if len(code) != DIGITS or not code.isdigit():
        return None
    step_now = current_step(now)
    found: int | None = None
    # Every candidate is compared (constant time), so timing does not tell which step matched.
    for step in range(step_now - DRIFT_STEPS, step_now + DRIFT_STEPS + 1):
        if hmac.compare_digest(code_at_step(secret, step), code) and found is None:
            found = step
    if found is None or (last_used_step is not None and found <= last_used_step):
        return None
    return found


def new_recovery_codes() -> list[str]:
    codes = []
    for _ in range(RECOVERY_CODE_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        codes.append("-".join(raw[i : i + 4] for i in range(0, RECOVERY_CODE_LENGTH, 4)))
    return codes


def normalize_recovery_code(typed: str) -> str | None:
    """Uppercase, without spaces and hyphens; None if it cannot be a recovery code."""
    cleaned = typed.replace("-", "").replace(" ", "").upper()
    if len(cleaned) != RECOVERY_CODE_LENGTH or any(c not in _RECOVERY_ALPHABET for c in cleaned):
        return None
    return cleaned


def hash_recovery_code(normalized: str) -> bytes:
    return hashlib.sha256(normalized.encode("ascii")).digest()

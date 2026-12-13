"""Password hashing (Argon2id) and password rules.

SECURITY.md section 1 and NIST SP 800-63B: at least 12 characters, no forced symbols, common and
easy-to-guess passwords refused. Passwords are Unicode-normalised (NFKC) before hashing, so the
same password typed on different keyboards gives the same hash.
"""

import secrets
import threading
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from zxcvbn import zxcvbn

MIN_LENGTH = 12
MAX_LENGTH = 128
# zxcvbn score 0-4; 3 = "safely unguessable" for an online attacker. zxcvbn refuses inputs longer
# than 72 characters, so only the first 72 are scored (a longer password is long enough anyway).
MIN_STRENGTH_SCORE = 3
_SCORED_LENGTH = 72
_PRODUCT_WORDS = ("neuroscan", "neuroscanai")

# Argon2id parameters, chosen in docs/decisions.md (D18). OWASP minimum: m = 19 MiB, t = 2, p = 1.
TIME_COST = 2
MEMORY_COST_KIB = 64 * 1024
PARALLELISM = 1

# Each hash uses 64 MiB. At most this many run at once, so a burst of logins cannot use up memory.
_MAX_CONCURRENT_HASHES = 4
_hash_slots = threading.BoundedSemaphore(_MAX_CONCURRENT_HASHES)

_hasher = PasswordHasher(
    time_cost=TIME_COST,
    memory_cost=MEMORY_COST_KIB,
    parallelism=PARALLELISM,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


@dataclass(frozen=True)
class PasswordCheck:
    ok: bool
    needs_rehash: bool = False


def normalize_password(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def hash_password(password: str) -> str:
    with _hash_slots:
        return _hasher.hash(normalize_password(password))


def verify_password(stored_hash: str, password: str) -> PasswordCheck:
    """Check a password. needs_rehash is True when the stored hash uses older, weaker parameters."""
    with _hash_slots:
        try:
            _hasher.verify(stored_hash, normalize_password(password))
        except (VerificationError, InvalidHashError):
            return PasswordCheck(ok=False)
    return PasswordCheck(ok=True, needs_rehash=_hasher.check_needs_rehash(stored_hash))


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(32))


def warm_up() -> None:
    """Create the dummy hash at start-up, so the first unknown-email login is not slower."""
    _dummy_hash()


def dummy_verify(password: str) -> None:
    """Do the same work as a real check, for an email that has no account.

    The reply then takes as long as for a real account, so response time does not reveal
    which emails are registered.
    """
    verify_password(_dummy_hash(), password)


def _context_words(email: str | None) -> list[str]:
    words = list(_PRODUCT_WORDS)
    if email:
        local = email.split("@", 1)[0]
        words += [email, local]
        words += [w for w in local.replace("_", ".").replace("-", ".").split(".") if len(w) >= 3]
    return words


def password_problems(password: str, *, email: str | None = None) -> list[str]:
    """Reasons the password is refused; empty when it is acceptable."""
    normalized = normalize_password(password)
    if len(normalized) < MIN_LENGTH:
        return [f"Use at least {MIN_LENGTH} characters."]
    if len(normalized) > MAX_LENGTH:
        return [f"Use at most {MAX_LENGTH} characters."]
    result = zxcvbn(normalized[:_SCORED_LENGTH], user_inputs=_context_words(email))
    if int(result["score"]) < MIN_STRENGTH_SCORE:
        return [
            "This password is too common or too easy to guess. "
            "A longer phrase of unrelated words works well."
        ]
    return []


def hasher_parameters() -> tuple[int, int, int]:
    """(time_cost, memory_cost in KiB, parallelism) actually used, for tests and docs."""
    return (_hasher.time_cost, _hasher.memory_cost, _hasher.parallelism)

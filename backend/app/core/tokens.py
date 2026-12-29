"""Access tokens (JWT) and CSRF tokens.

Access token: a JWT signed with HMAC-SHA256, valid 15 minutes (SECURITY.md section 4). The algorithm
is pinned: tokens with "alg": "none" or any other algorithm are refused, and so are tokens without
the expected issuer, audience, type and expiry. It names the user (sub) and the login session (sid);
the server still checks on every request that the session was not ended (logout is immediate).

CSRF token (double-submit, signed): "<random>.<HMAC of random>", sent as a cookie the page can read
and repeated by the page in the X-CSRF-Token header. Another site can make the browser send the
cookie but cannot read it, so it cannot fill in the header. The signature means a cookie planted by
someone else is refused too.

Remembered device (D252): the same form, "<random>.<HMAC of random>", in an HttpOnly cookie. The
signature refuses made-up values before the database is asked; the database decides if it counts.

The keys are derived from SESSION_SECRET with different labels, so one key never serves two jobs.
All comparisons are constant time (hmac.compare_digest; PyJWT uses it for signatures).
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt

ALGORITHM = "HS256"
ACCESS_TOKEN_TTL = timedelta(minutes=15)
ISSUER = "neuroscanai-api"
AUDIENCE = "neuroscanai-web"
# A label, not a secret: the S105/B105 markers mark the line as reviewed.
_TOKEN_TYPE = "access"  # noqa: S105  # nosec B105


def derive_key(secret: str, label: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), label.encode("ascii"), hashlib.sha256).digest()


def access_key(secret: str) -> bytes:
    return derive_key(secret, "access-token-v1")


def csrf_key(secret: str) -> bytes:
    return derive_key(secret, "csrf-token-v1")


@dataclass(frozen=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID


def create_access_token(
    *, user_id: uuid.UUID, session_id: uuid.UUID, secret: str, now: datetime
) -> str:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "typ": _TOKEN_TYPE,
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": uuid.uuid4().hex,
        "iat": now,
        "nbf": now,
        "exp": now + ACCESS_TOKEN_TTL,
    }
    return jwt.encode(claims, access_key(secret), algorithm=ALGORITHM)


def read_access_token(token: str, *, secret: str) -> AccessClaims | None:
    """The claims of a valid token; None for anything expired, forged, altered or malformed."""
    try:
        claims = jwt.decode(
            token,
            access_key(secret),
            algorithms=[ALGORITHM],  # pinned: the token's own "alg" header is never trusted
            audience=AUDIENCE,
            issuer=ISSUER,
            options={"require": ["exp", "iat", "nbf", "sub", "sid", "iss", "aud", "typ"]},
        )
        if claims["typ"] != _TOKEN_TYPE:
            return None
        return AccessClaims(user_id=uuid.UUID(claims["sub"]), session_id=uuid.UUID(claims["sid"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        return None


def _sign(nonce: str, key: bytes) -> str:
    return hmac.new(key, nonce.encode("ascii"), hashlib.sha256).hexdigest()


def new_csrf_token(*, secret: str) -> str:
    nonce = secrets.token_urlsafe(32)
    return f"{nonce}.{_sign(nonce, csrf_key(secret))}"


def csrf_token_valid(cookie: str | None, header: str | None, *, secret: str) -> bool:
    if not cookie or not header or len(cookie) > 200 or len(header) > 200:
        return False
    if not hmac.compare_digest(cookie.encode(), header.encode()):
        return False
    return _signed_nonce(cookie, csrf_key(secret)) is not None


def _signed_nonce(value: str, key: bytes) -> str | None:
    """The random part, if the signature is ours."""
    nonce, _, signature = value.partition(".")
    if not nonce or not signature or not nonce.isascii():
        return None
    return nonce if hmac.compare_digest(signature.encode(), _sign(nonce, key).encode()) else None


def device_key(secret: str) -> bytes:
    return derive_key(secret, "remembered-device-v1")


def new_device_token(*, secret: str) -> tuple[str, str]:
    """The random part (only its hash is stored) and the signed value for the cookie."""
    nonce = secrets.token_urlsafe(32)
    return nonce, f"{nonce}.{_sign(nonce, device_key(secret))}"


def read_device_token(cookie: str | None, *, secret: str) -> str | None:
    if not cookie or len(cookie) > 200:
        return None
    return _signed_nonce(cookie, device_key(secret))

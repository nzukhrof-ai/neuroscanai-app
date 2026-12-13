"""Access tokens (pinned algorithm, required claims) and signed CSRF tokens."""

import base64
import json
import uuid
import warnings
from datetime import timedelta

import jwt
import pytest
from jwt.warnings import InsecureKeyLengthWarning

from app.core.time import utcnow
from app.core.tokens import (
    AUDIENCE,
    ISSUER,
    access_key,
    create_access_token,
    csrf_token_valid,
    new_csrf_token,
    read_access_token,
)

SECRET = "test-only-session-secret-0123456789-abcdefghij"
OTHER_SECRET = "another-test-secret-0123456789-abcdefghijklmn"
USER, SESSION = uuid.uuid4(), uuid.uuid4()


def _claims(**changes: object) -> dict[str, object]:
    now = utcnow()
    claims: dict[str, object] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "typ": "access",
        "sub": str(USER),
        "sid": str(SESSION),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=15),
    }
    claims.update(changes)
    return claims


def _b64(data: dict[str, object]) -> str:
    raw = json.dumps(data, default=str).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def test_valid_token_round_trip() -> None:
    token = create_access_token(user_id=USER, session_id=SESSION, secret=SECRET, now=utcnow())
    claims = read_access_token(token, secret=SECRET)
    assert claims is not None
    assert (claims.user_id, claims.session_id) == (USER, SESSION)


def test_header_names_hs256() -> None:
    token = create_access_token(user_id=USER, session_id=SESSION, secret=SECRET, now=utcnow())
    assert jwt.get_unverified_header(token)["alg"] == "HS256"


def test_expired_token_is_refused() -> None:
    old = utcnow() - timedelta(minutes=16)
    token = create_access_token(user_id=USER, session_id=SESSION, secret=SECRET, now=old)
    assert read_access_token(token, secret=SECRET) is None


def test_token_from_another_secret_is_refused() -> None:
    token = create_access_token(user_id=USER, session_id=SESSION, secret=OTHER_SECRET, now=utcnow())
    assert read_access_token(token, secret=SECRET) is None


def test_alg_none_is_refused() -> None:
    now = int(utcnow().timestamp())
    payload = _claims(iat=now, nbf=now, exp=now + 900)
    unsigned = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(payload)}."
    assert read_access_token(unsigned, secret=SECRET) is None


@pytest.mark.parametrize("algorithm", ["HS384", "HS512"])
def test_other_algorithms_are_refused_even_with_the_right_key(algorithm: str) -> None:
    # The attacker's token: PyJWT warns that the key is short for these algorithms; not our code.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", InsecureKeyLengthWarning)
        token = jwt.encode(_claims(), access_key(SECRET), algorithm=algorithm)
    assert read_access_token(token, secret=SECRET) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "someone-else"},
        {"iss": "someone-else"},
        {"typ": "refresh"},
        {"sub": "not-a-uuid"},
        {"nbf": utcnow() + timedelta(minutes=5)},
    ],
)
def test_wrong_claims_are_refused(changes: dict[str, object]) -> None:
    token = jwt.encode(_claims(**changes), access_key(SECRET), algorithm="HS256")
    assert read_access_token(token, secret=SECRET) is None


@pytest.mark.parametrize("missing", ["exp", "sid", "sub", "typ", "aud", "iss"])
def test_missing_claims_are_refused(missing: str) -> None:
    claims = _claims()
    del claims[missing]
    token = jwt.encode(claims, access_key(SECRET), algorithm="HS256")
    assert read_access_token(token, secret=SECRET) is None


def test_tampered_payload_is_refused() -> None:
    token = create_access_token(user_id=USER, session_id=SESSION, secret=SECRET, now=utcnow())
    header, _, signature = token.split(".")
    forged = _b64({**_claims(), "sub": str(uuid.uuid4())})
    assert read_access_token(f"{header}.{forged}.{signature}", secret=SECRET) is None


@pytest.mark.parametrize("garbage", ["", "abc", "a.b.c", "é.é.é"])
def test_garbage_is_refused_without_crashing(garbage: str) -> None:
    assert read_access_token(garbage, secret=SECRET) is None


# ------------------------------------------------------------------ CSRF


def test_csrf_token_matching_cookie_and_header_is_accepted() -> None:
    token = new_csrf_token(secret=SECRET)
    assert csrf_token_valid(token, token, secret=SECRET)


def test_csrf_tokens_are_random() -> None:
    assert new_csrf_token(secret=SECRET) != new_csrf_token(secret=SECRET)


@pytest.mark.parametrize(
    ("cookie", "header"),
    [
        (None, "x"),
        ("x", None),
        ("", ""),
    ],
)
def test_csrf_missing_parts_are_refused(cookie: str | None, header: str | None) -> None:
    assert not csrf_token_valid(cookie, header, secret=SECRET)


def test_csrf_header_must_match_cookie() -> None:
    first, second = new_csrf_token(secret=SECRET), new_csrf_token(secret=SECRET)
    assert not csrf_token_valid(first, second, secret=SECRET)


def test_csrf_unsigned_value_is_refused() -> None:
    # Someone who could plant a cookie still cannot make a valid one without the secret.
    assert not csrf_token_valid("planted.value", "planted.value", secret=SECRET)
    assert not csrf_token_valid("planted", "planted", secret=SECRET)


def test_csrf_token_from_another_secret_is_refused() -> None:
    token = new_csrf_token(secret=OTHER_SECRET)
    assert not csrf_token_valid(token, token, secret=SECRET)


def test_csrf_non_ascii_does_not_crash() -> None:
    assert not csrf_token_valid("é.é", "é.é", secret=SECRET)

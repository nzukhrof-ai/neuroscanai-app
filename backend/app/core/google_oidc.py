"""Sign in with Google: OpenID Connect, authorization code flow with PKCE (SECURITY.md section 3).

What is checked on Google's ID token (joserfc, from the Authlib project):
- signature with Google's published keys (RS256 only; any other algorithm is refused),
- issuer is Google, audience is our client ID (and "azp" too when present),
- expiry and issue time (60 s leeway for clock differences),
- the nonce we created for this sign-in, so an ID token cannot be replayed into another one.
State, the browser binding and the PKCE verifier are checked by app/services/google_sign_in.py.

Endpoints are Google's fixed, documented ones (no discovery request needed). Every call has a
timeout. Google's access and refresh tokens are never stored: only the ID token is read, once.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx2
from authlib.oauth2.rfc7636 import (  # type: ignore[import-untyped]  # Authlib has no type stubs
    create_s256_code_challenge,
)
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
# A URL, not a secret: the S105/B105 markers mark the line as reviewed.
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ["https://accounts.google.com", "accounts.google.com"]
SCOPES = "openid email"
HTTP_TIMEOUT_SECONDS = 10.0
KEYS_CACHE_SECONDS = 60 * 60
LEEWAY_SECONDS = 60


class GoogleError(Exception):
    """Google refused, could not be reached, or sent something that failed a check."""


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str  # Google's fixed account id ("sub")
    email: str
    email_verified: bool


class GoogleClient:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        http: httpx2.Client,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http = http
        self._clock = clock
        self._keys: KeySet | None = None
        self._keys_fetched_at = 0.0

    def authorization_url(self, *, state: str, nonce: str, code_verifier: str) -> str:
        query = {
            "response_type": "code",
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "scope": SCOPES,
            "state": state,
            "nonce": nonce,
            "code_challenge": create_s256_code_challenge(code_verifier),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def exchange_code(self, *, code: str, code_verifier: str) -> str:
        """Swap the one-time code for Google's ID token."""
        try:
            response = self._http.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": code_verifier,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Accept": "application/json"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
        except httpx2.HTTPError as exc:
            raise GoogleError("token request failed") from exc
        if response.status_code != 200:
            # Google's error code only (e.g. invalid_grant); never the request or the body.
            logger.warning("Google token endpoint answered %s", response.status_code)
            raise GoogleError("token request refused")
        id_token = _json(response).get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise GoogleError("no ID token in the reply")
        return id_token

    def verify_id_token(self, id_token: str, *, nonce: str) -> GoogleIdentity:
        try:
            token = self._decode(id_token)
            registry = jwt.JWTClaimsRegistry(
                now=int(self._clock()),
                leeway=LEEWAY_SECONDS,
                iss={"essential": True, "values": ISSUERS},
                aud={"essential": True, "value": self._client_id},
                sub={"essential": True},
                exp={"essential": True},
                iat={"essential": True},
                nonce={"essential": True, "value": nonce},
                email={"essential": True},
            )
            registry.validate(token.claims)
        except (JoseError, ValueError, TypeError, KeyError) as exc:
            raise GoogleError(f"ID token refused: {type(exc).__name__}") from exc
        claims = token.claims
        azp = claims.get("azp")
        if azp is not None and azp != self._client_id:
            raise GoogleError("ID token was issued to another client")
        subject, email = claims["sub"], claims["email"]
        if not isinstance(subject, str) or not isinstance(email, str) or len(subject) > 255:
            raise GoogleError("ID token claims have the wrong type")
        return GoogleIdentity(
            subject=subject,
            email=email.strip().lower(),
            email_verified=claims.get("email_verified") is True,
        )

    def _decode(self, id_token: str) -> Any:
        keys = self._key_set(force=False)
        try:
            return jwt.decode(id_token, keys, algorithms=["RS256"])
        except JoseError:
            # Google rotates its keys; a token signed with a new key needs a fresh copy, once.
            return jwt.decode(id_token, self._key_set(force=True), algorithms=["RS256"])

    def _key_set(self, *, force: bool) -> KeySet:
        fresh = self._clock() - self._keys_fetched_at < KEYS_CACHE_SECONDS
        if self._keys is not None and fresh and not force:
            return self._keys
        try:
            response = self._http.get(JWKS_URL, timeout=HTTP_TIMEOUT_SECONDS)
        except httpx2.HTTPError as exc:
            raise GoogleError("could not fetch Google's keys") from exc
        if response.status_code != 200:
            raise GoogleError("could not fetch Google's keys")
        try:
            self._keys = KeySet.import_key_set(_json(response))  # type: ignore[arg-type]
        except (JoseError, ValueError, TypeError, KeyError) as exc:
            raise GoogleError("Google's keys could not be read") from exc
        self._keys_fetched_at = self._clock()
        return self._keys


def _json(response: httpx2.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError as exc:
        raise GoogleError("reply is not JSON") from exc
    if not isinstance(body, dict):
        raise GoogleError("reply is not a JSON object")
    return body

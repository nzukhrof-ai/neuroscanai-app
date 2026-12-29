"""Sign in with Google, against a fake Google (own RSA key, token and key endpoints).

No test talks to the real Google. The fake signs ID tokens itself, so every check on the token
(signature, issuer, audience, expiry, nonce, azp) can be tested with a bad value.
"""

import base64
import hashlib
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import OctKey, RSAKey
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.cookies import GOOGLE_FLOW_COOKIE, GOOGLE_PENDING_COOKIE, LOGIN_CODE_COOKIE
from app.api.deps import get_google
from app.core import totp
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.google_oidc import JWKS_URL, TOKEN_URL, GoogleClient
from app.core.time import utcnow
from app.models import ExternalIdentity, IdentityProvider, User
from app.services.two_factor import secret_context
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events

CLIENT_ID = "test-client.apps.googleusercontent.com"
REDIRECT_URI = "https://testserver/auth/google/callback"
FRONTEND = "http://localhost:3000"


class FakeGoogle:
    """Google's token and key endpoints. The ID token carries the nonce from the start step."""

    def __init__(self) -> None:
        self.key = RSAKey.generate_key(2048, parameters={"kid": "k1", "alg": "RS256"})
        self.published = [self.key]
        self.subject = "google-sub-1"
        self.email = "new.person@example.com"
        self.email_verified = True
        self.nonce = ""
        self.claim_changes: dict[str, Any] = {}
        self.signing_key: Any = None  # None: self.key
        self.header: dict[str, str] = {"alg": "RS256", "kid": "k1"}
        self.token_status = 200
        self.network_down = False
        self.token_requests: list[dict[str, list[str]]] = []
        self.key_requests = 0

    def id_token(self) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "azp": CLIENT_ID,
            "sub": self.subject,
            "email": self.email,
            "email_verified": self.email_verified,
            "iat": now,
            "exp": now + 3600,
            "nonce": self.nonce,
        }
        claims.update(self.claim_changes)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(self.header, claims, self.signing_key or self.key)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.network_down:
            raise httpx2.ConnectError("down", request=request)
        url = str(request.url)
        if url == TOKEN_URL:
            self.token_requests.append(parse_qs(request.content.decode()))
            if self.token_status != 200:
                return httpx2.Response(self.token_status, json={"error": "invalid_grant"})
            return httpx2.Response(200, json={"id_token": self.id_token(), "access_token": "x"})
        if url == JWKS_URL:
            self.key_requests += 1
            keys = [k.as_dict(private=False) for k in self.published]
            return httpx2.Response(200, json={"keys": keys})
        return httpx2.Response(404)


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def make_google_api(make_api: ApiFactory, google: FakeGoogle) -> Callable[[], TestClient]:
    client = GoogleClient(
        client_id=CLIENT_ID,
        client_secret="test-client-secret",
        redirect_uri=REDIRECT_URI,
        http=httpx2.Client(transport=httpx2.MockTransport(google.handle)),
    )

    def build() -> TestClient:
        api = make_api()
        api.app.dependency_overrides[get_google] = lambda: client  # type: ignore[attr-defined]
        return api

    return build


@pytest.fixture
def gapi(make_google_api: Callable[[], TestClient]) -> TestClient:
    return make_google_api()


def start(api: TestClient, google: FakeGoogle) -> dict[str, str]:
    response = api.get("/auth/google/start", follow_redirects=False)
    assert response.status_code == 303
    query = {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}
    google.nonce = query["nonce"]
    return query


def come_back(api: TestClient, google: FakeGoogle, **params: str) -> str:
    """Start, then return from Google. Gives where the browser is sent (path and query)."""
    state = start(api, google)["state"]
    response = api.get(
        "/auth/google/callback",
        params={"code": "one-time-code", "state": state, **params},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert location.startswith(FRONTEND)
    return location[len(FRONTEND) :]


# ------------------------------------------------------------------ start


def test_not_configured_answers_404(api: TestClient) -> None:
    assert api.get("/auth/google/start", follow_redirects=False).status_code == 404
    assert api.get("/auth/google/callback", follow_redirects=False).status_code == 404


def test_start_sends_the_browser_to_google_with_pkce_state_and_nonce(
    gapi: TestClient, google: FakeGoogle
) -> None:
    response = gapi.get("/auth/google/start", follow_redirects=False)
    target = urlparse(response.headers["location"])
    assert f"{target.scheme}://{target.netloc}{target.path}" == (
        "https://accounts.google.com/o/oauth2/v2/auth"
    )
    query = {k: v[0] for k, v in parse_qs(target.query).items()}
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT_URI
    assert query["response_type"] == "code"
    assert query["scope"] == "openid email"
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 43 and len(query["nonce"]) >= 43
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{GOOGLE_FLOW_COOKIE}=")
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert part.lower() in cookie.lower()


def test_token_request_carries_the_pkce_verifier_that_matches_the_challenge(
    gapi: TestClient, google: FakeGoogle
) -> None:
    query = start(gapi, google)
    gapi.get(
        "/auth/google/callback",
        params={"code": "one-time-code", "state": query["state"]},
        follow_redirects=False,
    )
    sent = google.token_requests[0]
    verifier = sent["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge.decode() == query["code_challenge"]
    assert sent["code"] == ["one-time-code"]
    assert sent["redirect_uri"] == [REDIRECT_URI]
    assert sent["grant_type"] == ["authorization_code"]


# ------------------------------------------------------------------ new account


def test_new_person_finishes_sign_up_with_consent_and_role(
    gapi: TestClient, google: FakeGoogle, db: Session
) -> None:
    assert come_back(gapi, google) == "/sign-up/google"
    assert gapi.get("/auth/google/pending").json() == {
        "kind": "sign_up",
        "email": "new.person@example.com",
    }
    assert gapi.get("/auth/me").status_code == 401  # no account and no session yet

    response = gapi.post("/auth/google/sign-up", json={"role": "researcher", "consent": True})
    assert response.status_code == 200, response.text
    assert response.json()["has_password"] is False
    assert response.json()["role"] == "researcher"
    assert response.json()["suggest_two_factor"] is False  # no banner for Google accounts (D250)
    assert gapi.get("/auth/me").status_code == 200

    user = db.scalar(select(User).where(User.email == "new.person@example.com"))
    assert user is not None
    assert user.password_hash is None
    assert user.is_email_verified
    link = db.scalar(select(ExternalIdentity).where(ExternalIdentity.user_id == user.id))
    assert link is not None and link.subject == "google-sub-1"
    registered = next(e for e in audit_events(db) if e.event_type == "auth.registered")
    assert registered.details["method"] == "google"
    # The pending step is used up.
    assert (
        gapi.post("/auth/google/sign-up", json={"role": "researcher", "consent": True}).status_code
        == 401
    )


@pytest.mark.parametrize(
    "body",
    [
        {"role": "researcher"},
        {"role": "researcher", "consent": False},
        {"role": "admin", "consent": True},
        {"role": "clinician", "consent": True, "email": "other@example.com"},
    ],
)
def test_sign_up_needs_consent_and_a_normal_role(
    gapi: TestClient, google: FakeGoogle, body: dict[str, Any]
) -> None:
    come_back(gapi, google)
    assert gapi.post("/auth/google/sign-up", json=body).status_code == 422


def test_unverified_google_email_is_refused(
    gapi: TestClient, google: FakeGoogle, db: Session
) -> None:
    google.email_verified = False
    assert come_back(gapi, google) == "/sign-in?error=google_email_not_verified"
    assert db.scalars(select(User)).all() == []


# ------------------------------------------------------------------ linked account


def _linked_user(db: Session, google: FakeGoogle, **fields: Any) -> User:
    user = add_user(db, google.email, **fields)
    db.add(
        ExternalIdentity(
            user_id=user.id,
            provider=IdentityProvider.GOOGLE,
            subject=google.subject,
            email=google.email,
        )
    )
    db.commit()
    return user


def test_linked_account_signs_in(gapi: TestClient, google: FakeGoogle, db: Session) -> None:
    user = _linked_user(db, google)
    assert come_back(gapi, google) == "/"
    assert gapi.get("/auth/me").json()["id"] == str(user.id)
    events = [e for e in audit_events(db) if e.event_type == "auth.login_succeeded"]
    assert events[-1].details["method"] == "google"


def test_linked_account_is_found_by_google_id_not_by_email(
    gapi: TestClient, google: FakeGoogle, db: Session
) -> None:
    user = _linked_user(db, google)
    google.email = "changed.address@example.com"  # people can change their Google address
    assert come_back(gapi, google) == "/"
    assert gapi.get("/auth/me").json()["id"] == str(user.id)


def test_2fa_still_applies_after_google(
    gapi: TestClient,
    google: FakeGoogle,
    db: Session,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _linked_user(db, google)
    secret = totp.new_secret()
    user.totp_secret_enc = FieldCipher(settings.master_key_bytes).encrypt(
        secret.encode(), context=secret_context(user.id)
    )
    user.totp_enabled_at = utcnow()
    db.commit()

    assert come_back(gapi, google) == "/sign-in/code"
    assert gapi.cookies.get(LOGIN_CODE_COOKIE)
    assert gapi.get("/auth/me").status_code == 401  # no session before the code
    now = time.time()
    monkeypatch.setattr(totp, "_now", lambda: now)
    code = totp.code_at_step(secret, totp.current_step(now))
    assert gapi.post("/auth/login/2fa", json={"code": code}).status_code == 200
    assert gapi.get("/auth/me").status_code == 200


# ------------------------------------------------------------------ linking to a password account


def test_existing_account_links_after_its_password(
    gapi: TestClient, google: FakeGoogle, db: Session, outbox: Outbox
) -> None:
    user = add_user(db, google.email)
    assert come_back(gapi, google) == "/sign-in/google/link"
    assert gapi.get("/auth/google/pending").json()["kind"] == "link"
    assert gapi.get("/auth/me").status_code == 401  # Google alone does not open the account

    wrong = gapi.post("/auth/google/link", json={"password": "wrong password, long enough"})
    assert wrong.status_code == 401
    db.refresh(user)
    assert user.failed_login_count == 1
    assert db.scalars(select(ExternalIdentity)).all() == []

    right = gapi.post("/auth/google/link", json={"password": PASSWORD})
    assert right.status_code == 200, right.text
    assert right.json()["suggest_two_factor"] is False  # linked to Google now (D250)
    assert gapi.get("/auth/me").json()["id"] == str(user.id)
    assert db.scalar(select(ExternalIdentity.subject)) == google.subject
    assert "google_linked" in outbox.kinds()
    assert "auth.google_linked" in [e.event_type for e in audit_events(db)]
    db.refresh(user)
    assert user.failed_login_count == 0
    # Next time Google alone is enough.
    assert come_back(gapi, google) == "/"


def test_link_with_2fa_account_asks_for_the_code(
    gapi: TestClient, google: FakeGoogle, db: Session, settings: Settings
) -> None:
    user = add_user(db, google.email)
    user.totp_secret_enc = FieldCipher(settings.master_key_bytes).encrypt(
        totp.new_secret().encode(), context=secret_context(user.id)
    )
    user.totp_enabled_at = utcnow()
    db.commit()
    come_back(gapi, google)
    response = gapi.post("/auth/google/link", json={"password": PASSWORD})
    assert response.status_code == 202
    assert response.json()["code_required"] is True
    assert gapi.get("/auth/me").status_code == 401


def test_locked_account_cannot_be_linked(gapi: TestClient, google: FakeGoogle, db: Session) -> None:
    user = add_user(db, google.email)
    user.failed_login_count = 10
    user.locked_until = utcnow().replace(year=utcnow().year + 1)
    db.commit()
    come_back(gapi, google)
    assert gapi.post("/auth/google/link", json={"password": PASSWORD}).status_code == 429


def test_account_linked_to_another_google_account_is_refused(
    gapi: TestClient, google: FakeGoogle, db: Session
) -> None:
    user = add_user(db, google.email)
    db.add(
        ExternalIdentity(
            user_id=user.id,
            provider=IdentityProvider.GOOGLE,
            subject="another-google-account",
            email=google.email,
        )
    )
    db.commit()
    assert come_back(gapi, google) == "/sign-in?error=google_other_account"


def test_pending_steps_need_their_cookie(gapi: TestClient, google: FakeGoogle, db: Session) -> None:
    add_user(db, google.email)
    come_back(gapi, google)
    gapi.cookies.delete(GOOGLE_PENDING_COOKIE)
    assert gapi.get("/auth/google/pending").status_code == 401
    assert gapi.post("/auth/google/link", json={"password": PASSWORD}).status_code == 401


def test_link_step_cannot_be_used_for_sign_up(
    gapi: TestClient, google: FakeGoogle, db: Session
) -> None:
    add_user(db, google.email)
    come_back(gapi, google)
    assert (
        gapi.post("/auth/google/sign-up", json={"role": "clinician", "consent": True}).status_code
        == 401
    )


# ------------------------------------------------------------------ state and browser binding


def test_callback_without_the_flow_cookie_is_refused(
    gapi: TestClient, google: FakeGoogle, make_google_api: Callable[[], TestClient]
) -> None:
    state = start(gapi, google)["state"]
    other_browser = make_google_api()
    response = other_browser.get(
        "/auth/google/callback",
        params={"code": "c", "state": state},
        follow_redirects=False,
    )
    assert response.headers["location"] == f"{FRONTEND}/sign-in?error=google_expired"
    assert google.token_requests == []  # the code was never even exchanged


def test_unknown_state_is_refused(gapi: TestClient, google: FakeGoogle) -> None:
    start(gapi, google)
    response = gapi.get(
        "/auth/google/callback", params={"code": "c", "state": "made-up"}, follow_redirects=False
    )
    assert response.headers["location"].endswith("error=google_expired")


def test_state_works_once(gapi: TestClient, google: FakeGoogle, db: Session) -> None:
    _linked_user(db, google)
    state = start(gapi, google)["state"]
    params = {"code": "c", "state": state}
    first = gapi.get("/auth/google/callback", params=params, follow_redirects=False)
    assert first.headers["location"] == f"{FRONTEND}/"
    second = gapi.get("/auth/google/callback", params=params, follow_redirects=False)
    assert second.headers["location"].endswith("error=google_expired")


def test_cancel_at_google(gapi: TestClient, google: FakeGoogle) -> None:
    assert come_back(gapi, google, error="access_denied") == "/sign-in?error=google_cancelled"
    assert google.token_requests == []


# ------------------------------------------------------------------ ID token checks


@pytest.mark.parametrize(
    "changes",
    [
        {"aud": "someone-else.apps.googleusercontent.com"},
        {"iss": "https://accounts.example.com"},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
        {"nonce": "a-different-nonce"},
        {"nonce": None},
        {"azp": "someone-else.apps.googleusercontent.com"},
        {"sub": None},
        {"email": None},
    ],
)
def test_bad_id_tokens_are_refused(
    gapi: TestClient, google: FakeGoogle, db: Session, changes: dict[str, Any]
) -> None:
    google.claim_changes = changes
    assert come_back(gapi, google) == "/sign-in?error=google_failed"
    assert db.scalars(select(User)).all() == []


def test_token_signed_with_another_key_is_refused(gapi: TestClient, google: FakeGoogle) -> None:
    google.signing_key = RSAKey.generate_key(2048, parameters={"kid": "k1"})
    assert come_back(gapi, google) == "/sign-in?error=google_failed"


def test_hmac_signed_token_is_refused(gapi: TestClient, google: FakeGoogle) -> None:
    google.signing_key = OctKey.generate_key(256)
    google.header = {"alg": "HS256", "kid": "k1"}
    assert come_back(gapi, google) == "/sign-in?error=google_failed"


def test_google_key_rotation_is_followed(gapi: TestClient, google: FakeGoogle, db: Session) -> None:
    _linked_user(db, google)
    assert come_back(gapi, google) == "/"  # keys fetched and cached
    new_key = RSAKey.generate_key(2048, parameters={"kid": "k2", "alg": "RS256"})
    google.published = [google.key, new_key]
    google.signing_key = new_key
    google.header = {"alg": "RS256", "kid": "k2"}
    assert come_back(gapi, google) == "/"
    assert google.key_requests == 2


def test_token_endpoint_refusal_and_network_failure(gapi: TestClient, google: FakeGoogle) -> None:
    google.token_status = 400
    assert come_back(gapi, google) == "/sign-in?error=google_failed"
    google.token_status = 200
    google.network_down = True
    assert come_back(gapi, google) == "/sign-in?error=google_failed"


def test_password_sign_in_to_a_google_only_account_fails_like_a_wrong_password(
    gapi: TestClient, google: FakeGoogle
) -> None:
    come_back(gapi, google)
    gapi.post("/auth/google/sign-up", json={"role": "clinician", "consent": True})
    gapi.post("/auth/logout")
    response = gapi.post("/auth/login", json={"email": google.email, "password": PASSWORD})
    assert response.status_code == 401

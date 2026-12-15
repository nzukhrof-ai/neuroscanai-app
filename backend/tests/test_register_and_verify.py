"""Register, confirm email, resend the link."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.rate_limit import RedisContext
from app.core.time import utcnow
from app.models import EmailToken, EmailTokenPurpose, User, UserRole
from app.services.accounts import hash_token
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events, register_body, token_from

# ------------------------------------------------------------------ register


def test_register_creates_unverified_account_and_sends_link(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    response = api.post("/auth/register", json=register_body("New.Clinician@Example.com"))
    assert response.status_code == 202

    user = db.scalar(select(User).where(User.email == "new.clinician@example.com"))
    assert user is not None
    assert user.is_email_verified is False
    assert user.role is UserRole.CLINICIAN
    assert user.consented_at is not None
    assert user.password_hash is not None
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash

    assert outbox.kinds() == ["verify_email"]
    assert outbox.sent[0].to == "new.clinician@example.com"
    raw = token_from(outbox.sent[0])
    stored = db.scalar(select(EmailToken).where(EmailToken.user_id == user.id))
    assert stored is not None
    assert stored.token_hash == hash_token(raw)  # only the hash is stored
    assert stored.token_hash != raw.encode()
    assert timedelta(hours=23) < stored.expires_at - utcnow() <= timedelta(hours=24)

    events = audit_events(db)
    assert [e.event_type for e in events] == ["auth.registered"]
    assert events[0].actor_user_id == user.id
    assert events[0].details == {"role": "clinician", "ip": "testclient"}


def test_researcher_can_register(api: TestClient, db: Session) -> None:
    api.post("/auth/register", json=register_body(role="researcher"))
    user = db.scalar(select(User))
    assert user is not None
    assert user.role is UserRole.RESEARCHER


def test_same_reply_whether_or_not_the_email_exists(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    add_user(db, "taken@example.com")
    new = api.post("/auth/register", json=register_body("someone.new@example.com"))
    taken = api.post("/auth/register", json=register_body("TAKEN@example.com"))
    assert (new.status_code, new.json()) == (taken.status_code, taken.json())
    assert db.scalar(select(User).where(User.email == "taken@example.com")) is not None
    assert len(list(db.scalars(select(User)))) == 2  # no duplicate account
    # The real owner is told, by email only.
    assert outbox.kinds() == ["verify_email", "account_exists"]
    assert outbox.sent[1].to == "taken@example.com"


def test_registering_again_while_unverified_sends_a_fresh_link(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    api.post("/auth/register", json=register_body())
    api.post("/auth/register", json=register_body())
    first, second = token_from(outbox.sent[0]), token_from(outbox.sent[1])
    assert first != second
    # Only the newest link works.
    assert api.post("/auth/verify-email", json={"token": first}).status_code == 400
    assert api.post("/auth/verify-email", json={"token": second}).status_code == 200


def test_account_emails_are_capped_per_address(api: TestClient, outbox: Outbox) -> None:
    for _ in range(5):
        response = api.post("/auth/register", json=register_body())
        assert response.status_code == 202  # the reply never changes
    assert len(outbox.sent) == 3  # but at most 3 emails an hour reach the inbox


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"password": "short-pass"}, "password"),
        ({"password": "password1234"}, "password"),
        ({"password": "x" * 129}, "password"),
        ({"email": "not-an-email"}, "email"),
        ({"role": "admin"}, "role"),
        ({"consent": False}, "consent"),
        ({"is_admin": True}, "is_admin"),  # unknown fields are refused
    ],
)
def test_invalid_registrations_are_refused(
    api: TestClient, db: Session, outbox: Outbox, changes: dict[str, object], field: str
) -> None:
    body = register_body()
    body.update(changes)
    response = api.post("/auth/register", json=body)
    assert response.status_code == 422
    assert field in {str(part) for error in response.json()["detail"] for part in error["loc"]}
    assert db.scalar(select(User)) is None
    assert outbox.sent == []


def test_consent_is_required(api: TestClient) -> None:
    body = register_body()
    del body["consent"]
    assert api.post("/auth/register", json=body).status_code == 422


def test_password_never_appears_in_the_audit_log(api: TestClient, db: Session) -> None:
    api.post("/auth/register", json=register_body())
    for event in audit_events(db):
        assert PASSWORD not in str(event.details)


def test_register_is_rate_limited_per_ip(api: TestClient) -> None:
    for n in range(10):
        assert (
            api.post("/auth/register", json=register_body(f"u{n}@example.com")).status_code == 202
        )
    refused = api.post("/auth/register", json=register_body("u10@example.com"))
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) > 0
    # The page adds the wait from the header, so the text must not say it as well.
    assert refused.json() == {"detail": "Too many requests."}


def test_redis_down_refuses_registration(make_api: ApiFactory, db: Session) -> None:
    dead = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.5, socket_timeout=0.5)
    client = make_api(redis_ctx=RedisContext(dead))
    response = client.post("/auth/register", json=register_body())
    assert response.status_code == 503
    assert db.scalar(select(User)) is None


# ------------------------------------------------------------------ verify email


def _register_and_get_token(api: TestClient, outbox: Outbox) -> str:
    api.post("/auth/register", json=register_body())
    return token_from(outbox.sent[-1])


def test_link_confirms_the_email(api: TestClient, db: Session, outbox: Outbox) -> None:
    token = _register_and_get_token(api, outbox)
    response = api.post("/auth/verify-email", json={"token": token})
    assert response.status_code == 200

    user = db.scalar(select(User))
    assert user is not None
    db.refresh(user)
    assert user.is_email_verified
    assert [e.event_type for e in audit_events(db)][-1] == "auth.email_verified"


def test_link_works_only_once(api: TestClient, outbox: Outbox) -> None:
    token = _register_and_get_token(api, outbox)
    assert api.post("/auth/verify-email", json={"token": token}).status_code == 200
    again = api.post("/auth/verify-email", json={"token": token})
    assert again.status_code == 400
    assert again.json() == {"detail": "This link is invalid or has expired. Ask for a new one."}


def test_expired_link_is_refused(api: TestClient, db: Session, outbox: Outbox) -> None:
    token = _register_and_get_token(api, outbox)
    stored = db.scalar(select(EmailToken))
    assert stored is not None
    stored.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert api.post("/auth/verify-email", json={"token": token}).status_code == 400


def test_unknown_token_is_refused(api: TestClient) -> None:
    assert api.post("/auth/verify-email", json={"token": "A" * 43}).status_code == 400


def test_reset_token_cannot_confirm_an_email(api: TestClient, db: Session) -> None:
    user = add_user(db, verified=False)
    raw = "R" * 43
    db.add(
        EmailToken(
            user_id=user.id,
            purpose=EmailTokenPurpose.RESET_PASSWORD,
            token_hash=hash_token(raw),
            expires_at=utcnow() + timedelta(minutes=30),
        )
    )
    db.commit()
    assert api.post("/auth/verify-email", json={"token": raw}).status_code == 400
    db.refresh(user)
    assert not user.is_email_verified


@pytest.mark.parametrize("token", ["short", "has spaces in it ......", "x" * 129, "a/b" * 10])
def test_malformed_tokens_are_refused_before_lookup(api: TestClient, token: str) -> None:
    assert api.post("/auth/verify-email", json={"token": token}).status_code == 422


# ------------------------------------------------------------------ resend


def test_resend_same_reply_for_every_case(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db, "verified@example.com", verified=True)
    add_user(db, "pending@example.com", verified=False)
    replies = [
        api.post("/auth/resend-verification", json={"email": email})
        for email in ("nobody@example.com", "verified@example.com", "pending@example.com")
    ]
    assert len({(r.status_code, r.text) for r in replies}) == 1
    assert replies[0].status_code == 202
    # Only the unverified account gets a link.
    assert [e.to for e in outbox.sent] == ["pending@example.com"]


def test_resend_replaces_the_old_link(api: TestClient, outbox: Outbox) -> None:
    old = _register_and_get_token(api, outbox)
    api.post("/auth/resend-verification", json={"email": "new.clinician@example.com"})
    new = token_from(outbox.sent[-1])
    assert api.post("/auth/verify-email", json={"token": old}).status_code == 400
    assert api.post("/auth/verify-email", json={"token": new}).status_code == 200

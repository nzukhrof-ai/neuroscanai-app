"""Forgotten password: request a link, choose a new password."""

import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.mailer import OutgoingEmail
from app.core.time import utcnow
from app.models import EmailToken, EmailTokenPurpose, User
from app.services.accounts import hash_token
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events, register_body, token_from

NEW_PASSWORD = "amber canyon whistle forty"


def reset_token(email: OutgoingEmail) -> str:
    match = re.search(r"/reset-password#token=([A-Za-z0-9_-]+)", email.body)
    assert match, "no reset link in the email"
    return match.group(1)


def request_reset(api: TestClient, email: str = "clinician@example.com") -> int:
    return api.post("/auth/password-reset/request", json={"email": email}).status_code


def confirm(api: TestClient, token: str, password: str = NEW_PASSWORD) -> int:
    response = api.post("/auth/password-reset/confirm", json={"token": token, "password": password})
    return response.status_code


def login_status(api: TestClient, password: str, email: str = "clinician@example.com") -> int:
    return api.post("/auth/login", json={"email": email, "password": password}).status_code


# ------------------------------------------------------------------ request


def test_request_sends_a_30_minute_single_use_link(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    user = add_user(db)
    assert request_reset(api) == 202
    assert outbox.kinds() == ["password_reset"]
    raw = reset_token(outbox.sent[0])

    stored = db.scalar(select(EmailToken).where(EmailToken.user_id == user.id))
    assert stored is not None
    assert stored.purpose is EmailTokenPurpose.RESET_PASSWORD
    assert stored.token_hash == hash_token(raw)  # only the hash is stored
    assert timedelta(minutes=29) < stored.expires_at - utcnow() <= timedelta(minutes=30)
    assert [e.event_type for e in audit_events(db)] == ["auth.password_reset_requested"]


def test_same_reply_whether_or_not_the_email_exists(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    add_user(db)
    known = api.post("/auth/password-reset/request", json={"email": "clinician@example.com"})
    unknown = api.post("/auth/password-reset/request", json={"email": "nobody@example.com"})
    assert (known.status_code, known.text) == (unknown.status_code, unknown.text)
    assert [e.to for e in outbox.sent] == ["clinician@example.com"]


def test_reset_emails_are_capped_per_address(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db)
    assert [request_reset(api) for _ in range(5)] == [202] * 5
    assert len(outbox.sent) == 3


def test_new_request_cancels_the_older_link(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db)
    request_reset(api)
    request_reset(api)
    old, new = reset_token(outbox.sent[0]), reset_token(outbox.sent[1])
    assert confirm(api, old) == 400
    assert confirm(api, new) == 200


def test_request_is_rate_limited_per_ip(api: TestClient) -> None:
    for n in range(10):
        assert request_reset(api, f"u{n}@example.com") == 202
    assert request_reset(api, "u10@example.com") == 429


def test_request_works_while_the_account_is_locked(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    user = add_user(db)
    user.failed_login_count = 10
    user.locked_until = utcnow() + timedelta(minutes=15)
    db.commit()
    assert request_reset(api) == 202
    assert outbox.kinds() == ["password_reset"]


# ------------------------------------------------------------------ confirm


def test_reset_changes_the_password(api: TestClient, db: Session, outbox: Outbox) -> None:
    user = add_user(db)
    before = user.password_changed_at
    request_reset(api)
    response = api.post(
        "/auth/password-reset/confirm",
        json={"token": reset_token(outbox.sent[0]), "password": NEW_PASSWORD},
    )
    assert response.status_code == 200
    assert response.json() == {"message": "Password changed. Sign in with your new password."}

    db.refresh(user)
    assert user.password_changed_at > before
    assert login_status(api, PASSWORD) == 401
    assert login_status(api, NEW_PASSWORD) == 200
    assert outbox.kinds() == ["password_reset", "password_changed"]
    assert "auth.password_reset_completed" in [e.event_type for e in audit_events(db)]


def test_link_works_only_once(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db)
    request_reset(api)
    token = reset_token(outbox.sent[0])
    assert confirm(api, token) == 200
    assert confirm(api, token, "another long passphrase here") == 400


def test_expired_link_is_refused(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db)
    request_reset(api)
    stored = db.scalar(select(EmailToken))
    assert stored is not None
    stored.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert confirm(api, reset_token(outbox.sent[0])) == 400
    assert login_status(api, PASSWORD) == 200  # password unchanged


def test_verify_email_token_cannot_reset_a_password(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    api.post("/auth/register", json=register_body("clinician@example.com"))
    verify_token = token_from(outbox.sent[0])
    assert confirm(api, verify_token) == 400


def test_reset_token_cannot_confirm_an_email(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db, verified=False)
    request_reset(api)
    response = api.post("/auth/verify-email", json={"token": reset_token(outbox.sent[0])})
    assert response.status_code == 400


def test_unknown_link_is_refused(api: TestClient) -> None:
    assert confirm(api, "A" * 43) == 400


@pytest.mark.parametrize("weak", ["short-pass", "password1234", "clinician12345"])
def test_weak_new_password_is_refused_and_the_link_still_works(
    api: TestClient, db: Session, outbox: Outbox, weak: str
) -> None:
    add_user(db)
    request_reset(api)
    token = reset_token(outbox.sent[0])
    response = api.post("/auth/password-reset/confirm", json={"token": token, "password": weak})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "password"]
    assert confirm(api, token) == 200  # not used up by the refused attempt


def test_reset_signs_out_every_session(make_api: ApiFactory, db: Session, outbox: Outbox) -> None:
    add_user(db)
    laptop, phone, helper = make_api(), make_api(), make_api()
    for client in (laptop, phone):
        assert login_status(client, PASSWORD) == 200
        assert client.get("/auth/me").status_code == 200

    request_reset(helper)
    assert confirm(helper, reset_token(outbox.sent[0])) == 200
    assert laptop.get("/auth/me").status_code == 401
    assert phone.post("/auth/refresh").status_code == 401
    completed = [e for e in audit_events(db) if e.event_type == "auth.password_reset_completed"]
    assert completed[0].details["revoked"] == 2


def test_reset_clears_the_lockout(api: TestClient, db: Session, outbox: Outbox) -> None:
    user = add_user(db)
    user.failed_login_count = 13
    user.locked_until = utcnow() + timedelta(minutes=30)
    db.commit()

    request_reset(api)
    assert confirm(api, reset_token(outbox.sent[0])) == 200
    db.refresh(user)
    assert user.failed_login_count == 0
    assert user.locked_until is None
    assert login_status(api, NEW_PASSWORD) == 200  # no wait, no lock


def test_reset_confirms_an_unverified_email(api: TestClient, db: Session, outbox: Outbox) -> None:
    user = add_user(db, verified=False)
    request_reset(api)
    assert confirm(api, reset_token(outbox.sent[0])) == 200
    db.refresh(user)
    assert user.is_email_verified  # only the owner of the address could open the link
    assert login_status(api, NEW_PASSWORD) == 200


def test_reset_clears_this_browsers_cookies(api: TestClient, db: Session, outbox: Outbox) -> None:
    add_user(db)
    login_status(api, PASSWORD)
    request_reset(api)
    response = api.post(
        "/auth/password-reset/confirm",
        json={"token": reset_token(outbox.sent[0]), "password": NEW_PASSWORD},
    )
    cookies = [line.lower() for line in response.headers.get_list("set-cookie")]
    assert any(line.startswith("__host-ns_access=") and "max-age=0" in line for line in cookies)


def test_new_password_never_reaches_the_audit_log(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    add_user(db)
    request_reset(api)
    confirm(api, reset_token(outbox.sent[0]))
    for event in audit_events(db):
        assert NEW_PASSWORD not in str(event.details)


def test_old_password_hash_is_gone(api: TestClient, db: Session, outbox: Outbox) -> None:
    user = add_user(db)
    old_hash = user.password_hash
    request_reset(api)
    confirm(api, reset_token(outbox.sent[0]))
    stored = db.get(User, user.id)
    assert stored is not None
    db.refresh(stored)
    assert stored.password_hash != old_hash
    assert stored.password_hash is not None
    assert stored.password_hash.startswith("$argon2id$")

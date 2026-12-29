"""Remember this device for 30 days (D252): what it skips, for whom, and when it ends."""

import hashlib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.cookies import DEVICE_COOKIE
from app.core import totp
from app.core.config import Settings
from app.core.time import utcnow
from app.core.tokens import new_device_token
from app.models import TrustedDevice, User, UserRole
from app.services import admin_tools, password_reset, two_factor
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events, turn_on_2fa
from tests.test_google_sign_in import (
    FakeGoogle,
    _linked_user,
    come_back,
    gapi,
    google,
    make_google_api,
    start,
)

__all__ = ["gapi", "google", "make_google_api"]  # fixtures

ORIGIN = "http://localhost:3000"


def current_code(secret: str, steps: int = 0) -> str:
    return totp.code_at_step(secret, totp.current_step(totp._now()) + steps)


def password_step(api: TestClient, user: User, password: str = PASSWORD) -> int:
    body = {"email": user.email, "password": password}
    return api.post("/auth/login", json=body).status_code


def sign_in(api: TestClient, db: Session, user: User, secret: str, *, remember: bool) -> str:
    """Both steps; returns the Set-Cookie line of the device cookie, or ""."""
    assert password_step(api, user) == 202
    user.totp_last_step = None  # the same code again within 30 seconds
    db.commit()
    body = {"code": current_code(secret), "remember_device": remember}
    answer = api.post("/auth/login/2fa", json=body)
    assert answer.status_code == 200, answer.text
    lines = answer.headers.get_list("set-cookie")
    return next((line for line in lines if line.startswith(DEVICE_COOKIE)), "")


def devices(db: Session) -> list[TrustedDevice]:
    db.expire_all()
    return list(db.scalars(select(TrustedDevice)))


@pytest.fixture
def owner(db: Session) -> User:
    return add_user(db)


@pytest.fixture
def secret(db: Session, settings: Settings, owner: User) -> str:
    return turn_on_2fa(db, settings, owner)


def test_off_unless_asked_for(api: TestClient, db: Session, owner: User, secret: str) -> None:
    assert sign_in(api, db, owner, secret, remember=False) == ""
    assert devices(db) == []
    assert password_step(api, owner) == 202


def test_a_remembered_browser_skips_the_code_but_not_the_password(
    api: TestClient, make_api: ApiFactory, db: Session, owner: User, secret: str
) -> None:
    line = sign_in(api, db, owner, secret, remember=True)
    for part in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=2592000"):
        assert part.lower() in line.lower()
    [device] = devices(db)
    raw = api.cookies[DEVICE_COOKIE].partition(".")[0]
    assert device.token_hash == hashlib.sha256(raw.encode()).digest()  # only the hash is stored
    assert device.expires_at - device.created_at == timedelta(days=30)

    assert password_step(api, owner, "not the password at all") == 401
    assert password_step(api, owner) == 200
    assert audit_events(db)[-1].details["method"] == "remembered_device"
    assert api.get("/auth/2fa/devices").json() == {"count": 1}
    assert password_step(make_api(), owner) == 202  # another browser


def test_30_days_are_not_extended_by_use(
    api: TestClient, db: Session, owner: User, secret: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    [device] = devices(db)
    ends = device.expires_at
    assert password_step(api, owner) == 200
    assert devices(db)[0].expires_at == ends
    devices(db)[0].expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert password_step(api, owner) == 202


def test_forged_and_foreign_cookies_are_refused(
    api: TestClient, db: Session, settings: Settings, owner: User, secret: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    mine = api.cookies[DEVICE_COOKIE]
    other = add_user(db, "other@example.com")
    turn_on_2fa(db, settings, other)
    assert password_step(api, other) == 202  # somebody else on the same computer
    session_secret = settings.session_secret.get_secret_value()
    unknown = new_device_token(secret=session_secret)[1]
    foreign_key = new_device_token(secret="x" * 64)[1]
    for value in (mine[:-1] + "x", mine.partition(".")[0], unknown, foreign_key, "."):
        api.cookies.clear()
        api.headers["X-CSRF-Token"] = api.get("/auth/csrf").json()["csrf_token"]
        api.cookies.set(DEVICE_COOKIE, value)
        assert password_step(api, owner) == 202


def test_admins_always_enter_the_code(
    api: TestClient, db: Session, settings: Settings, owner: User, secret: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    admin_tools.set_role(db, owner, UserRole.ADMIN, origin=ORIGIN)
    assert devices(db) == []
    assert password_step(api, owner) == 202
    assert sign_in(api, db, owner, secret, remember=True) == ""  # asking has no effect
    assert devices(db) == []
    # Also if a device were there anyway:
    raw, cookie = new_device_token(secret=settings.session_secret.get_secret_value())
    db.add(
        TrustedDevice(
            user_id=owner.id,
            token_hash=hashlib.sha256(raw.encode()).digest(),
            expires_at=utcnow() + timedelta(days=1),
        )
    )
    db.commit()
    api.cookies.delete(DEVICE_COOKIE)
    api.cookies.set(DEVICE_COOKIE, cookie)
    assert password_step(api, owner) == 202


def test_forget_all_devices(api: TestClient, db: Session, owner: User, secret: str) -> None:
    sign_in(api, db, owner, secret, remember=True)
    answer = api.delete("/auth/2fa/devices")
    assert answer.status_code == 204
    assert DEVICE_COOKIE not in api.cookies
    assert devices(db) == []
    event = audit_events(db)[-1]
    assert (event.event_type, event.details["devices"]) == ("auth.devices_forgotten", 1)
    assert api.get("/auth/me").status_code == 200  # the session itself goes on


def test_forgetting_needs_a_session(api: TestClient) -> None:
    assert api.get("/auth/2fa/devices").status_code == 401
    assert api.delete("/auth/2fa/devices").status_code == 401


def test_a_new_password_forgets_the_devices(
    api: TestClient, db: Session, outbox: Outbox, owner: User, secret: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    assert api.post("/auth/password-reset/request", json={"email": owner.email}).status_code == 202
    token = outbox.sent[-1].body.split("#token=")[1].split()[0]
    chosen = "a new and long passphrase 77"
    done = password_reset.complete_reset(db, token=token, password=chosen, ip="test", origin=ORIGIN)
    assert done.outcome is password_reset.ResetOutcome.DONE
    assert devices(db) == []
    assert password_step(api, owner, chosen) == 202


@pytest.mark.parametrize("how", ["disable", "reset by an administrator", "sign out everywhere"])
def test_what_else_forgets_the_devices(
    api: TestClient, db: Session, owner: User, secret: str, how: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    if how == "disable":
        body = {"password": PASSWORD, "code": current_code(secret, 1)}
        assert api.post("/auth/2fa/disable", json=body).status_code == 200
    elif how == "sign out everywhere":
        assert api.post("/auth/logout-all").status_code == 204
    else:
        two_factor.reset_by_administrator(db, owner, origin=ORIGIN)
    assert devices(db) == []


def test_a_lock_forgets_the_devices(api: TestClient, db: Session, owner: User, secret: str) -> None:
    sign_in(api, db, owner, secret, remember=True)
    owner.failed_login_count = 9
    db.commit()
    assert password_step(api, owner, "not the password at all") == 401  # the tenth: locked
    assert password_step(api, owner) == 429
    assert devices(db) == []


def test_a_device_does_not_open_a_locked_account(
    api: TestClient, db: Session, owner: User, secret: str
) -> None:
    sign_in(api, db, owner, secret, remember=True)
    owner.locked_until = utcnow() + timedelta(minutes=15)
    db.commit()
    assert password_step(api, owner) == 429


def test_google_sign_in_skips_the_code_on_a_remembered_browser(
    gapi: TestClient,
    google: FakeGoogle,
    db: Session,
    settings: Settings,
) -> None:
    user = _linked_user(db, google)
    secret = turn_on_2fa(db, settings, user)
    sign_in(gapi, db, user, secret, remember=True)
    start(gapi, google)
    assert come_back(gapi, google) == "/"
    assert audit_events(db)[-1].details["method"] == "remembered_device"

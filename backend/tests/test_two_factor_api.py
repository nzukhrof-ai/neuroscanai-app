"""Two-factor authentication through the API: setup, sign-in with a code, lockout, settings."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.cookies import ACCESS_COOKIE, LOGIN_CODE_COOKIE
from app.core import totp
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.time import utcnow
from app.models import RecoveryCode, RefreshToken, User, UserRole
from app.services.two_factor import secret_context
from tests.conftest import ApiFactory, Outbox, SleepRecorder
from tests.helpers import PASSWORD, add_user, audit_events

WRONG = "wrong password, long enough"


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def advance(self, steps: int = 1) -> None:
        self.now += steps * totp.STEP_SECONDS


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clock]:
    fake = Clock()
    monkeypatch.setattr(totp, "_now", lambda: fake.now)
    yield fake


def code(secret: str, clock: Clock) -> str:
    return totp.code_at_step(secret, totp.current_step(clock.now))


def wrong_code(secret: str, clock: Clock) -> str:
    right = {totp.code_at_step(secret, totp.current_step(clock.now) + d) for d in (-1, 0, 1)}
    candidate = 0
    while f"{candidate:06d}" in right:
        candidate += 1
    return f"{candidate:06d}"


def sign_in(
    api: TestClient, email: str = "clinician@example.com", password: str = PASSWORD
) -> httpx2.Response:
    return api.post("/auth/login", json={"email": email, "password": password})


@dataclass
class Enabled:
    user: User
    secret: str
    recovery_codes: list[str]


def enable(api: TestClient, db: Session, clock: Clock, user: User | None = None) -> Enabled:
    """A signed-in user who turned the app on through the API. The clock moves on one step."""
    user = user or add_user(db)
    assert sign_in(api).status_code == 200
    setup = api.post("/auth/2fa/setup", json={"password": PASSWORD})
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    confirm = api.post("/auth/2fa/confirm", json={"code": code(secret, clock)})
    assert confirm.status_code == 200, confirm.text
    clock.advance()
    db.refresh(user)
    return Enabled(user=user, secret=secret, recovery_codes=confirm.json()["recovery_codes"])


# ------------------------------------------------------------------ setup


def test_setup_needs_a_session(api: TestClient) -> None:
    assert api.post("/auth/2fa/setup", json={"password": PASSWORD}).status_code == 401


def test_setup_with_wrong_password_is_refused_and_counted(api: TestClient, db: Session) -> None:
    user = add_user(db)
    sign_in(api)
    response = api.post("/auth/2fa/setup", json={"password": WRONG})
    assert response.status_code == 401
    db.refresh(user)
    assert user.failed_login_count == 1
    assert user.totp_secret_enc is None


def test_setup_stores_the_secret_encrypted_and_changes_nothing_yet(
    api: TestClient, db: Session, settings: Settings, clock: Clock
) -> None:
    user = add_user(db)
    sign_in(api)
    body = api.post("/auth/2fa/setup", json={"password": PASSWORD}).json()
    assert set(body) == {"otpauth_uri", "secret"}
    assert body["otpauth_uri"].startswith("otpauth://totp/NeuroScanAI:")
    db.refresh(user)
    assert user.totp_secret_enc is not None
    assert body["secret"].encode() not in user.totp_secret_enc
    cipher = FieldCipher(settings.master_key_bytes)
    stored = cipher.decrypt(user.totp_secret_enc, context=secret_context(user.id))
    assert stored.decode() == body["secret"]
    assert user.totp_enabled_at is None
    assert api.get("/auth/me").json()["two_factor_enabled"] is False


def test_confirm_with_wrong_code_leaves_it_off(api: TestClient, db: Session, clock: Clock) -> None:
    user = add_user(db)
    sign_in(api)
    secret = api.post("/auth/2fa/setup", json={"password": PASSWORD}).json()["secret"]
    assert (
        api.post("/auth/2fa/confirm", json={"code": wrong_code(secret, clock)}).status_code == 401
    )
    db.refresh(user)
    assert user.totp_enabled_at is None
    assert user.failed_login_count == 0  # not counted during setup


def test_confirm_before_setup_is_refused(api: TestClient, db: Session) -> None:
    add_user(db)
    sign_in(api)
    assert api.post("/auth/2fa/confirm", json={"code": "123456"}).status_code == 409


def test_confirm_turns_it_on_returns_codes_once_and_ends_other_sessions(
    make_api: ApiFactory, db: Session, outbox: Outbox, clock: Clock
) -> None:
    other_device = make_api()
    user = add_user(db)
    assert sign_in(other_device).status_code == 200
    api = make_api()
    enabled = enable(api, db, clock, user)

    assert len(enabled.recovery_codes) == 10
    stored = list(db.scalars(select(RecoveryCode.code_hash)))
    assert len(stored) == 10
    for shown in enabled.recovery_codes:  # only hashes are stored
        assert shown.encode() not in b"".join(stored)
    assert api.get("/auth/me").json()["two_factor_enabled"] is True
    assert other_device.get("/auth/me").status_code == 401
    assert "2fa_enabled" in outbox.kinds()
    events = [e.event_type for e in audit_events(db)]
    assert "auth.2fa_setup_started" in events
    assert "auth.2fa_enabled" in events


def test_setup_when_already_on_is_refused(api: TestClient, db: Session, clock: Clock) -> None:
    enable(api, db, clock)
    assert api.post("/auth/2fa/setup", json={"password": PASSWORD}).status_code == 409


# ------------------------------------------------------------------ sign-in


def test_password_alone_no_longer_signs_in(api: TestClient, db: Session, clock: Clock) -> None:
    enable(api, db, clock)
    api.post("/auth/logout")
    api.cookies.clear()
    api.headers["X-CSRF-Token"] = api.get("/auth/csrf").json()["csrf_token"]

    response = sign_in(api)
    assert response.status_code == 202
    assert response.json()["code_required"] is True
    assert ACCESS_COOKIE not in response.cookies
    assert LOGIN_CODE_COOKIE in response.cookies
    assert api.get("/auth/me").status_code == 401


def _fresh(make_api: ApiFactory) -> TestClient:
    return make_api()


def test_right_code_completes_sign_in(make_api: ApiFactory, db: Session, clock: Clock) -> None:
    enabled = enable(make_api(), db, clock)
    api = _fresh(make_api)
    assert sign_in(api).status_code == 202
    response = api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)})
    assert response.status_code == 200, response.text
    assert response.json()["two_factor_enabled"] is True
    assert api.get("/auth/me").status_code == 200
    assert api.cookies.get(LOGIN_CODE_COOKIE) is None
    login_events = [e for e in audit_events(db) if e.event_type == "auth.login_succeeded"]
    assert login_events[-1].details["method"] == "authenticator"


def test_same_code_cannot_be_used_twice(make_api: ApiFactory, db: Session, clock: Clock) -> None:
    enabled = enable(make_api(), db, clock)
    used = code(enabled.secret, clock)
    first = _fresh(make_api)
    sign_in(first)
    assert first.post("/auth/login/2fa", json={"code": used}).status_code == 200
    second = _fresh(make_api)
    sign_in(second)
    assert second.post("/auth/login/2fa", json={"code": used}).status_code == 401


def test_code_without_password_step_is_refused(api: TestClient, db: Session, clock: Clock) -> None:
    enabled = enable(api, db, clock)
    api.cookies.clear()
    api.headers["X-CSRF-Token"] = api.get("/auth/csrf").json()["csrf_token"]
    response = api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)})
    assert response.status_code == 401
    assert "Sign in again" in response.json()["detail"]


def test_wrong_codes_count_toward_the_lockout(
    make_api: ApiFactory, db: Session, outbox: Outbox, clock: Clock
) -> None:
    enabled = enable(make_api(), db, clock)
    api = _fresh(make_api)
    sign_in(api)
    response = api.post("/auth/login/2fa", json={"code": wrong_code(enabled.secret, clock)})
    assert response.status_code == 401
    db.refresh(enabled.user)
    assert enabled.user.failed_login_count == 1

    # A correct password does not clear the count while the code step is still open.
    sign_in(_fresh(make_api))
    db.refresh(enabled.user)
    assert enabled.user.failed_login_count == 1

    # The 10th failure (passwords and codes together) locks the account.
    db.execute(update(User).where(User.id == enabled.user.id).values(failed_login_count=9))
    db.commit()
    api = _fresh(make_api)
    assert sign_in(api).status_code == 202
    api.post("/auth/login/2fa", json={"code": wrong_code(enabled.secret, clock)})
    db.refresh(enabled.user)
    assert enabled.user.locked_until is not None
    assert "account_locked" in outbox.kinds()
    assert sign_in(_fresh(make_api)).status_code == 429


def test_successful_code_clears_the_count(make_api: ApiFactory, db: Session, clock: Clock) -> None:
    enabled = enable(make_api(), db, clock)
    api = _fresh(make_api)
    sign_in(api)
    api.post("/auth/login/2fa", json={"code": wrong_code(enabled.secret, clock)})
    api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)})
    db.refresh(enabled.user)
    assert enabled.user.failed_login_count == 0


def test_five_wrong_codes_end_the_challenge(
    make_api: ApiFactory, db: Session, clock: Clock
) -> None:
    enabled = enable(make_api(), db, clock)
    api = _fresh(make_api)
    sign_in(api)
    for _ in range(5):
        assert (
            api.post(
                "/auth/login/2fa", json={"code": wrong_code(enabled.secret, clock)}
            ).status_code
            == 401
        )
    response = api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)})
    assert response.status_code == 401
    assert "Sign in again" in response.json()["detail"]


def test_wait_after_repeated_failures_applies_to_codes(
    make_api: ApiFactory, db: Session, sleeps: SleepRecorder, clock: Clock
) -> None:
    enabled = enable(make_api(), db, clock)
    db.execute(update(User).where(User.id == enabled.user.id).values(failed_login_count=6))
    db.commit()
    api = _fresh(make_api)
    sign_in(api)
    sleeps.waits.clear()
    api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)})
    assert sleeps.waits == [2]


def test_password_reset_cancels_an_open_challenge(
    make_api: ApiFactory, db: Session, clock: Clock
) -> None:
    enabled = enable(make_api(), db, clock)
    api = _fresh(make_api)
    sign_in(api)
    enabled.user.password_changed_at = utcnow()
    db.commit()
    assert (
        api.post("/auth/login/2fa", json={"code": code(enabled.secret, clock)}).status_code == 401
    )


# ------------------------------------------------------------------ recovery codes


def test_recovery_code_signs_in_once(
    make_api: ApiFactory, db: Session, outbox: Outbox, clock: Clock
) -> None:
    enabled = enable(make_api(), db, clock)
    typed = enabled.recovery_codes[0].lower().replace("-", " ")
    api = _fresh(make_api)
    sign_in(api)
    assert api.post("/auth/login/2fa", json={"code": typed}).status_code == 200
    assert "recovery_code_used" in outbox.kinds()
    used = next(e for e in audit_events(db) if e.event_type == "auth.recovery_code_used")
    assert used.details["remaining"] == 9

    again = _fresh(make_api)
    sign_in(again)
    assert again.post("/auth/login/2fa", json={"code": typed}).status_code == 401


def test_new_recovery_codes_replace_the_old_ones(
    make_api: ApiFactory, db: Session, clock: Clock
) -> None:
    api = make_api()
    enabled = enable(api, db, clock)
    response = api.post(
        "/auth/2fa/recovery-codes", json={"password": PASSWORD, "code": code(enabled.secret, clock)}
    )
    assert response.status_code == 200
    fresh_codes = response.json()["recovery_codes"]
    assert set(fresh_codes).isdisjoint(enabled.recovery_codes)

    old = _fresh(make_api)
    sign_in(old)
    assert old.post("/auth/login/2fa", json={"code": enabled.recovery_codes[1]}).status_code == 401
    new = _fresh(make_api)
    sign_in(new)
    assert new.post("/auth/login/2fa", json={"code": fresh_codes[0]}).status_code == 200


# ------------------------------------------------------------------ turning it off


def test_disable_needs_password_and_code(make_api: ApiFactory, db: Session, clock: Clock) -> None:
    api = make_api()
    enabled = enable(api, db, clock)
    assert (
        api.post(
            "/auth/2fa/disable", json={"password": WRONG, "code": code(enabled.secret, clock)}
        ).status_code
        == 401
    )
    assert (
        api.post(
            "/auth/2fa/disable",
            json={"password": PASSWORD, "code": wrong_code(enabled.secret, clock)},
        ).status_code
        == 401
    )
    db.refresh(enabled.user)
    assert enabled.user.has_totp
    assert enabled.user.failed_login_count == 2  # both counted


def test_disable_turns_it_off(
    make_api: ApiFactory, db: Session, outbox: Outbox, clock: Clock
) -> None:
    api = make_api()
    enabled = enable(api, db, clock)
    response = api.post(
        "/auth/2fa/disable", json={"password": PASSWORD, "code": code(enabled.secret, clock)}
    )
    assert response.status_code == 200
    db.refresh(enabled.user)
    assert enabled.user.totp_enabled_at is None
    assert enabled.user.totp_secret_enc is None
    assert db.scalars(select(RecoveryCode)).all() == []
    assert "2fa_disabled" in outbox.kinds()
    assert sign_in(_fresh(make_api)).status_code == 200  # password alone again


def test_admin_cannot_turn_it_off(make_api: ApiFactory, db: Session, clock: Clock) -> None:
    api = make_api()
    enabled = enable(api, db, clock)
    enabled.user.role = UserRole.ADMIN
    db.commit()
    response = api.post(
        "/auth/2fa/disable", json={"password": PASSWORD, "code": code(enabled.secret, clock)}
    )
    assert response.status_code == 403
    db.refresh(enabled.user)
    assert enabled.user.has_totp


# ------------------------------------------------------------------ accounts without a password


def test_account_without_password_must_have_signed_in_recently(
    api: TestClient, db: Session, clock: Clock
) -> None:
    user = add_user(db)
    sign_in(api)
    user.password_hash = None
    db.commit()
    assert api.post("/auth/2fa/setup", json={}).status_code == 200

    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id)
        .values(created_at=utcnow() - timedelta(minutes=11))
    )
    db.commit()
    assert api.post("/auth/2fa/setup", json={}).status_code == 403


def test_unknown_fields_and_bad_codes_are_refused(api: TestClient, db: Session) -> None:
    add_user(db)
    sign_in(api)
    assert api.post("/auth/2fa/setup", json={"password": PASSWORD, "x": 1}).status_code == 422
    assert api.post("/auth/2fa/confirm", json={"code": "12"}).status_code == 422
    assert api.post("/auth/2fa/confirm", json={"code": "<script>"}).status_code == 422


# ------------------------------------------------------------------ the dashboard's tip (D250)

TIP = "/auth/me/dismiss-two-factor-tip"


@pytest.mark.parametrize("role", [UserRole.CLINICIAN, UserRole.RESEARCHER])
def test_the_tip_is_shown_until_it_is_closed_for_good(
    make_api: ApiFactory, db: Session, role: UserRole
) -> None:
    add_user(db, role=role)
    api = make_api()
    assert sign_in(api).json()["suggest_two_factor"] is True
    assert api.post(TIP).json()["suggest_two_factor"] is False
    assert api.post(TIP).status_code == 200  # twice is harmless
    other_browser = make_api()
    assert sign_in(other_browser).json()["suggest_two_factor"] is False


def test_no_tip_with_two_factor_on(api: TestClient, db: Session, clock: Clock) -> None:
    enable(api, db, clock)
    assert api.get("/auth/me").json()["suggest_two_factor"] is False


def test_closing_the_tip_needs_a_session(api: TestClient) -> None:
    assert api.post(TIP).status_code == 401

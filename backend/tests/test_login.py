"""Sign-in: password check, delay, lockout, and no difference between known and unknown emails."""

import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest
from argon2 import PasswordHasher, Type
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api import auth as auth_api
from app.core import passwords
from app.core.rate_limit import Limit, RedisContext, email_subject
from app.core.time import utcnow
from app.models import User
from app.services import accounts
from tests.conftest import ApiFactory, Outbox, SleepRecorder
from tests.helpers import PASSWORD, add_user, audit_events

WRONG = "wrong password, long enough"


def login(api: TestClient, email: str, password: str) -> tuple[int, str]:
    response = api.post("/auth/login", json={"email": email, "password": password})
    return response.status_code, response.text


def test_right_password_signs_in(api: TestClient, db: Session) -> None:
    user = add_user(db)
    response = api.post(
        "/auth/login", json={"email": "Clinician@Example.com", "password": PASSWORD}
    )
    assert response.status_code == 200
    assert response.json() == {
        "id": str(user.id),
        "email": user.email,
        "full_name": None,
        "role": "clinician",
        "two_factor_enabled": False,
        "has_password": True,
        "photo_changed_at": None,
        "suggest_two_factor": True,
    }
    assert [e.event_type for e in audit_events(db)] == ["auth.login_succeeded"]


def test_wrong_password_and_unknown_email_get_the_same_reply(api: TestClient, db: Session) -> None:
    add_user(db)
    wrong = login(api, "clinician@example.com", WRONG)
    unknown = login(api, "nobody@example.com", WRONG)
    assert wrong == unknown
    assert wrong[0] == 401


def test_unknown_email_still_runs_an_argon2_check(
    api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def spy(password: str) -> None:
        calls.append(password)
        passwords.dummy_verify(password)

    monkeypatch.setattr(accounts, "dummy_verify", spy)
    login(api, "nobody@example.com", WRONG)
    assert calls == [WRONG]


def test_unverified_account_must_confirm_first(api: TestClient, db: Session) -> None:
    add_user(db, verified=False)
    status, body = login(api, "clinician@example.com", PASSWORD)
    assert status == 403
    assert "Confirm your email" in body
    # A wrong password does not reveal that the account is unverified.
    assert login(api, "clinician@example.com", WRONG)[0] == 401


def _attempts(api: TestClient, sleeps: SleepRecorder, email: str, n: int) -> list[object]:
    results: list[object] = []
    for _ in range(n):
        before = len(sleeps.waits)
        status, body = login(api, email, WRONG)
        results.append((status, body, sleeps.waits[before:]))
    return results


def test_delay_after_5_failures_and_lock_after_10(
    api: TestClient, db: Session, sleeps: SleepRecorder, outbox: Outbox
) -> None:
    user = add_user(db)
    results = _attempts(api, sleeps, "clinician@example.com", 11)
    waits = [r[2] for r in results]  # type: ignore[index]
    statuses = [r[0] for r in results]  # type: ignore[index]

    assert waits[:5] == [[]] * 5  # first five: no wait
    assert waits[5:10] == [[1], [2], [4], [8], [16]]  # then a growing wait
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429  # the 11th attempt finds the account locked
    assert waits[10] == []  # no point waiting when the answer is "locked"

    db.refresh(user)
    assert user.failed_login_count == 10
    assert user.locked_until is not None
    assert timedelta(minutes=14) < user.locked_until - utcnow() <= timedelta(minutes=15)
    assert outbox.kinds() == ["account_locked"]
    assert outbox.sent[0].to == "clinician@example.com"
    assert "auth.account_locked" in [e.event_type for e in audit_events(db)]


def test_locked_account_refuses_even_the_right_password(api: TestClient, db: Session) -> None:
    user = add_user(db)
    user.failed_login_count = 10
    user.locked_until = utcnow() + timedelta(minutes=15)
    db.commit()
    response = api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 429
    assert 0 < int(response.headers["retry-after"]) <= 900


def test_unknown_email_behaves_exactly_like_a_real_account(
    api: TestClient, db: Session, sleeps: SleepRecorder
) -> None:
    add_user(db)
    real = _attempts(api, sleeps, "clinician@example.com", 12)
    fake = _attempts(api, sleeps, "nobody@example.com", 12)
    assert real == fake


def test_lock_ends_after_15_minutes(
    api: TestClient, db: Session, sleeps: SleepRecorder, outbox: Outbox
) -> None:
    user = add_user(db)
    user.failed_login_count = 10
    user.locked_until = utcnow() - timedelta(seconds=1)
    db.commit()

    response = api.post("/auth/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200
    assert sleeps.waits == [30]  # still slowed down until a success
    db.refresh(user)
    assert user.failed_login_count == 0
    assert user.locked_until is None


@pytest.mark.parametrize(
    ("failures", "minutes"),
    [
        (9, None),
        (10, 15),  # first lock
        (11, None),  # after a lock ends: 3 more attempts
        (12, None),
        (13, 30),  # second lock
        (14, None),
        (16, 60),  # third lock
        (19, 60),  # never longer than 60
        (100, 60),
        (101, None),
    ],
)
def test_lock_schedule(failures: int, minutes: int | None) -> None:
    expected = None if minutes is None else timedelta(minutes=minutes)
    assert accounts.lock_after(failures) == expected


def _end_lock(db: Session, user_id: uuid.UUID) -> None:
    user = db.get(User, user_id)
    assert user is not None
    user.locked_until = utcnow() - timedelta(seconds=1)
    db.commit()


def test_after_a_lock_3_more_attempts_then_longer_locks(
    api: TestClient, db: Session, outbox: Outbox
) -> None:
    user = add_user(db)
    user.failed_login_count = 10  # first lock (15 minutes) has just ended
    db.commit()
    _end_lock(db, user.id)

    for expected_minutes in (30, 60, 60):
        assert [login(api, user.email, WRONG)[0] for _ in range(3)] == [401, 401, 401]
        db.refresh(user)
        assert user.locked_until is not None
        remaining = user.locked_until - utcnow()
        assert timedelta(minutes=expected_minutes - 1) < remaining
        assert remaining <= timedelta(minutes=expected_minutes)
        assert login(api, user.email, PASSWORD)[0] == 429  # locked, even the right password
        _end_lock(db, user.id)

    assert user.failed_login_count == 19
    assert outbox.kinds() == ["account_locked"] * 3  # the owner is told at every lock
    assert "30 minutes" in outbox.sent[0].body
    assert "60 minutes" in outbox.sent[1].body
    locks = [e.details for e in audit_events(db) if e.event_type == "auth.account_locked"]
    assert [d["minutes"] for d in locks] == [30, 60, 60]


def test_success_after_locks_clears_everything(api: TestClient, db: Session) -> None:
    user = add_user(db)
    user.failed_login_count = 16  # three locks so far
    db.commit()
    _end_lock(db, user.id)

    assert login(api, user.email, PASSWORD)[0] == 200
    db.refresh(user)
    assert (user.failed_login_count, user.locked_until) == (0, None)
    # A fresh start: one wrong password does not lock.
    assert login(api, user.email, WRONG)[0] == 401
    db.refresh(user)
    assert user.locked_until is None


def test_unknown_email_locks_escalate_the_same_way(
    api: TestClient, redis: RedisContext, sleeps: SleepRecorder
) -> None:
    email = "nobody@example.com"
    lock_key = redis.key("login-lock", email_subject(email))
    _attempts(api, sleeps, email, 10)
    assert 14 * 60 < int(redis.client.ttl(lock_key)) <= 15 * 60

    for expected_minutes in (30, 60):
        redis.client.delete(lock_key)  # the lock has ended
        statuses = [r[0] for r in _attempts(api, sleeps, email, 4)]  # type: ignore[index]
        assert statuses == [401, 401, 401, 429]
        ttl = int(redis.client.ttl(lock_key))
        assert (expected_minutes - 1) * 60 < ttl <= expected_minutes * 60


def test_known_and_unknown_emails_match_across_a_relock(
    api: TestClient, db: Session, redis: RedisContext, sleeps: SleepRecorder
) -> None:
    user = add_user(db)

    def run(email: str, end_lock: Callable[[], object]) -> list[object]:
        first = _attempts(api, sleeps, email, 11)
        end_lock()
        return first + _attempts(api, sleeps, email, 4)

    real = run(user.email, lambda: _end_lock(db, user.id))
    fake = run(
        "nobody@example.com",
        lambda: redis.client.delete(redis.key("login-lock", email_subject("nobody@example.com"))),
    )
    assert real == fake


def test_success_clears_the_failure_count(api: TestClient, db: Session) -> None:
    user = add_user(db)
    for _ in range(3):
        login(api, user.email, WRONG)
    assert login(api, user.email, PASSWORD)[0] == 200
    db.refresh(user)
    assert user.failed_login_count == 0


def test_old_weaker_hash_is_upgraded_at_sign_in(api: TestClient, db: Session) -> None:
    user = add_user(db)
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1, type=Type.ID)
    user.password_hash = weak.hash(PASSWORD)
    db.commit()

    assert login(api, user.email, PASSWORD)[0] == 200
    db.refresh(user)
    assert "m=65536,t=2,p=1" in user.password_hash


def test_audit_log_records_failures_without_the_password(api: TestClient, db: Session) -> None:
    user = add_user(db)
    login(api, user.email, WRONG)
    login(api, "nobody@example.com", WRONG)
    events = audit_events(db)
    assert [(e.event_type, e.details["reason"]) for e in events] == [
        ("auth.login_failed", "wrong_password"),
        ("auth.login_failed", "unknown_email"),
    ]
    assert events[0].actor_user_id == user.id
    assert events[1].actor_user_id is None
    for event in events:
        assert WRONG not in str(event.details)
        assert "nobody@example.com" not in str(event.details)


@pytest.mark.parametrize(
    "body",
    [
        {"email": "clinician@example.com"},
        {"email": "clinician@example.com", "password": ""},
        {"email": "clinician@example.com", "password": "x" * 129},
        {"email": "clinician@example.com", "password": PASSWORD, "remember": True},
    ],
)
def test_malformed_login_requests_are_refused(api: TestClient, body: dict[str, object]) -> None:
    assert api.post("/auth/login", json=body).status_code == 422


# ------------------------------------------------------------------ rate limits and client IP


@pytest.fixture
def tight_ip_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_api, "LOGIN_PER_IP", Limit("login-ip", 2, 15 * 60))


@pytest.mark.usefixtures("tight_ip_limit")
def test_login_is_rate_limited_per_ip(api: TestClient) -> None:
    assert login(api, "a@example.com", WRONG)[0] == 401
    assert login(api, "b@example.com", WRONG)[0] == 401
    assert login(api, "c@example.com", WRONG)[0] == 429


@pytest.mark.usefixtures("tight_ip_limit")
def test_behind_trusted_proxy_each_visitor_has_its_own_limit(make_api: ApiFactory) -> None:
    api = make_api(peer=("10.0.0.5", 443), trusted_proxies="10.0.0.5")

    def from_ip(ip: str) -> int:
        response = api.post(
            "/auth/login",
            json={"email": "a@example.com", "password": WRONG},
            headers={"X-Forwarded-For": ip},
        )
        return response.status_code

    assert [from_ip("198.51.100.1") for _ in range(3)] == [401, 401, 429]
    assert from_ip("198.51.100.2") == 401  # another visitor behind the same proxy


@pytest.mark.usefixtures("tight_ip_limit")
def test_forged_forwarded_for_does_not_dodge_the_limit(make_api: ApiFactory) -> None:
    # No trusted proxy: changing the header on every request must not help.
    api = make_api(peer=("203.0.113.9", 5000))
    statuses = [
        api.post(
            "/auth/login",
            json={"email": "a@example.com", "password": WRONG},
            headers={"X-Forwarded-For": f"198.51.100.{n}"},
        ).status_code
        for n in range(3)
    ]
    assert statuses == [401, 401, 429]


def test_audit_log_stores_the_real_client_ip(make_api: ApiFactory, db: Session) -> None:
    api = make_api(peer=("10.0.0.5", 443), trusted_proxies="10.0.0.5")
    api.post(
        "/auth/login",
        json={"email": "nobody@example.com", "password": WRONG},
        headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.7"},
    )
    assert audit_events(db)[-1].details["ip"] == "198.51.100.7"


def test_login_is_rate_limited_per_email(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_api, "LOGIN_PER_EMAIL", Limit("login-email", 2, 15 * 60))
    assert login(api, "a@example.com", WRONG)[0] == 401
    assert login(api, "A@example.com", WRONG)[0] == 401  # same address, other spelling
    assert login(api, "a@example.com", WRONG)[0] == 429
    assert login(api, "b@example.com", WRONG)[0] == 401


def test_account_without_password_gets_the_wrong_password_reply(
    api: TestClient, db: Session
) -> None:
    # Accounts created through Sign in with Google have no password (M2).
    user = add_user(db)
    user.password_hash = None
    db.commit()
    assert login(api, "clinician@example.com", PASSWORD) == login(
        api, "nobody@example.com", PASSWORD
    )
    db.refresh(user)
    assert user.failed_login_count == 1

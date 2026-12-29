"""Sessions: cookies, /auth/me, refresh rotation and reuse detection, CSRF, logout."""

import base64
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.cookies import ACCESS_COOKIE, CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE
from app.core.rate_limit import RedisContext
from app.core.time import utcnow
from app.core.tokens import create_access_token
from app.models import RefreshToken, User
from app.services import uploads
from app.services.sessions import MAX_SESSION_AGE
from app.services.sessions import _hash as hash_refresh_token
from app.services.storage import FileStore
from app.worker.process import process_scan
from tests.conftest import TEST_ENV, ApiFactory
from tests.fake_two_d import FakeTwoD
from tests.helpers import PASSWORD, add_user, audit_events
from tests.synthetic import png

SECRET = TEST_ENV["SESSION_SECRET"]


def sign_in(api: TestClient, db: Session, email: str = "clinician@example.com") -> User:
    user = db.scalar(select(User).where(User.email == email)) or add_user(db, email)
    response = api.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert response.status_code == 200
    return user


def with_cookies(api: TestClient, method: str, path: str, **cookies: str) -> int:
    """Send exactly these cookies (plus the CSRF pair), bypassing the client's cookie jar."""
    csrf = api.headers[CSRF_HEADER]
    jar = {CSRF_COOKIE: csrf, **cookies}
    header = "; ".join(f"{name}={value}" for name, value in jar.items())
    return api.request(method, path, headers={"Cookie": header}).status_code


def set_cookie_lines(response_headers: object) -> dict[str, str]:
    lines = response_headers.get_list("set-cookie")  # type: ignore[attr-defined]
    return {line.split("=", 1)[0]: line.lower() for line in lines}


# ------------------------------------------------------------------ login and cookies


def test_login_sets_safe_cookies(api: TestClient, db: Session) -> None:
    add_user(db)
    response = api.post(
        "/auth/login", json={"email": "clinician@example.com", "password": PASSWORD}
    )
    cookies = set_cookie_lines(response.headers)

    access = cookies[ACCESS_COOKIE]
    for flag in ("httponly", "secure", "samesite=strict", "path=/", "max-age=900"):
        assert flag in access
    refresh = cookies[REFRESH_COOKIE]
    for flag in ("httponly", "secure", "samesite=strict", "path=/auth", "max-age=604800"):
        assert flag in refresh
    # Tokens travel only in HttpOnly cookies, never in the body a script could read.
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        value = api.cookies.get(name)
        assert value is not None
        assert value not in response.text


def test_csrf_cookie_is_readable_by_the_page(make_api: ApiFactory) -> None:
    client = make_api(csrf=False)
    response = client.get("/auth/csrf")
    line = set_cookie_lines(response.headers)[CSRF_COOKIE]
    assert "httponly" not in line
    assert "secure" in line and "samesite=strict" in line
    assert response.json()["csrf_token"] == client.cookies.get(CSRF_COOKIE)


def test_me_after_login(api: TestClient, db: Session) -> None:
    user = sign_in(api, db)
    response = api.get("/auth/me")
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


def test_me_without_session_is_401(api: TestClient) -> None:
    response = api.get("/auth/me")
    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


def test_refresh_token_is_stored_hashed(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    raw = api.cookies.get(REFRESH_COOKIE)
    assert raw is not None
    rows = list(db.scalars(select(RefreshToken)))
    assert len(rows) == 1
    assert rows[0].token_hash == hash_refresh_token(raw)
    assert rows[0].token_hash != raw.encode()


def test_each_login_is_its_own_session(make_api: ApiFactory, db: Session) -> None:
    laptop, phone = make_api(), make_api()
    sign_in(laptop, db)
    sign_in(phone, db)
    families = {row.family_id for row in db.scalars(select(RefreshToken))}
    assert len(families) == 2


# ------------------------------------------------------------------ access token checks


def test_expired_access_token_is_refused(make_api: ApiFactory, db: Session) -> None:
    api = make_api()
    user = sign_in(api, db)
    session_id = db.scalars(select(RefreshToken.family_id)).one()
    stale = create_access_token(
        user_id=user.id, session_id=session_id, secret=SECRET, now=utcnow() - timedelta(minutes=16)
    )
    assert with_cookies(api, "GET", "/auth/me", **{ACCESS_COOKIE: stale}) == 401


def test_unsigned_alg_none_token_is_refused(make_api: ApiFactory, db: Session) -> None:
    api = make_api()
    user = sign_in(api, db)
    session_id = db.scalars(select(RefreshToken.family_id)).one()

    def b64(data: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    now = int(utcnow().timestamp())
    payload = {
        "iss": "neuroscanai-api",
        "aud": "neuroscanai-web",
        "typ": "access",
        "sub": str(user.id),
        "sid": str(session_id),
        "iat": now,
        "nbf": now,
        "exp": now + 900,
    }
    forged = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(payload)}."
    assert with_cookies(api, "GET", "/auth/me", **{ACCESS_COOKIE: forged}) == 401


def test_deleted_user_loses_access(api: TestClient, db: Session) -> None:
    user = sign_in(api, db)
    db.delete(user)
    db.commit()
    assert api.get("/auth/me").status_code == 401


# ------------------------------------------------------------------ refresh


def test_refresh_rotates_the_tokens(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    old_access, old_refresh = api.cookies.get(ACCESS_COOKIE), api.cookies.get(REFRESH_COOKIE)

    response = api.post("/auth/refresh")
    assert response.status_code == 204
    assert api.cookies.get(ACCESS_COOKIE) != old_access
    assert api.cookies.get(REFRESH_COOKIE) != old_refresh
    assert api.get("/auth/me").status_code == 200

    rows = list(db.scalars(select(RefreshToken).order_by(RefreshToken.created_at)))
    assert len(rows) == 2
    assert len({row.family_id for row in rows}) == 1  # same session
    assert rows[0].used_at is not None
    assert rows[1].used_at is None


def test_reusing_an_old_refresh_token_ends_the_whole_session(api: TestClient, db: Session) -> None:
    user = sign_in(api, db)
    stolen = api.cookies.get(REFRESH_COOKIE)
    assert stolen is not None
    assert api.post("/auth/refresh").status_code == 204  # the real user refreshes

    # The thief presents the old token.
    assert with_cookies(api, "POST", "/auth/refresh", **{REFRESH_COOKIE: stolen}) == 401

    # Every token of that session is now dead, including the real user's current ones.
    assert api.get("/auth/me").status_code == 401
    assert api.post("/auth/refresh").status_code == 401
    assert all(row.revoked_at is not None for row in db.scalars(select(RefreshToken)))
    reused = [e for e in audit_events(db) if e.event_type == "auth.refresh_token_reused"]
    assert len(reused) == 1
    assert reused[0].actor_user_id == user.id


def test_reuse_ends_only_that_session(make_api: ApiFactory, db: Session) -> None:
    laptop, phone = make_api(), make_api()
    sign_in(laptop, db)
    sign_in(phone, db)
    stolen = laptop.cookies.get(REFRESH_COOKIE)
    assert stolen is not None
    laptop.post("/auth/refresh")
    with_cookies(laptop, "POST", "/auth/refresh", **{REFRESH_COOKIE: stolen})
    assert laptop.get("/auth/me").status_code == 401
    assert phone.get("/auth/me").status_code == 200


def test_failed_refresh_clears_the_cookies(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    for row in db.scalars(select(RefreshToken)):
        row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    response = api.post("/auth/refresh")
    assert response.status_code == 401
    assert response.json() == {"detail": "Your session has ended. Sign in again."}
    cleared = set_cookie_lines(response.headers)
    assert "max-age=0" in cleared[ACCESS_COOKIE]
    assert "max-age=0" in cleared[REFRESH_COOKIE]


@pytest.mark.parametrize("value", [None, "not-a-real-token", "x" * 43])
def test_refresh_with_missing_or_unknown_token_is_401(
    make_api: ApiFactory, value: str | None
) -> None:
    api = make_api()
    cookies = {REFRESH_COOKIE: value} if value else {}
    assert with_cookies(api, "POST", "/auth/refresh", **cookies) == 401


# ------------------------------------------------------------------ 30-day maximum age


def _age_session(db: Session, started_ago: timedelta) -> RefreshToken:
    """Pretend the session began `started_ago`, with the caps its tokens would have had."""
    rows = list(db.scalars(select(RefreshToken).order_by(RefreshToken.created_at)))
    first = rows[0]
    first.created_at = utcnow() - started_ago
    for row in rows:
        row.expires_at = min(row.expires_at, first.created_at + MAX_SESSION_AGE)
    db.commit()
    return first


def test_refresh_near_the_limit_is_capped_at_30_days(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    assert api.post("/auth/refresh").status_code == 204
    first = _age_session(db, timedelta(days=30) - timedelta(hours=1))

    response = api.post("/auth/refresh")
    assert response.status_code == 204  # still inside the 30 days
    newest = db.scalars(select(RefreshToken).order_by(RefreshToken.created_at.desc())).first()
    assert newest is not None
    limit = first.created_at + MAX_SESSION_AGE
    assert abs(newest.expires_at - limit) < timedelta(seconds=1)  # not 7 days from now
    line = set_cookie_lines(response.headers)[REFRESH_COOKIE]
    max_age = int(line.split("max-age=")[1].split(";")[0])
    assert 3500 < max_age <= 3600  # the cookie ends with the session


def test_session_ends_at_30_days_even_when_active(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    assert api.post("/auth/refresh").status_code == 204  # used recently
    _age_session(db, timedelta(days=30, minutes=1))
    assert api.get("/auth/me").status_code == 401  # the access token stops at once
    assert api.post("/auth/refresh").status_code == 401


def test_refresh_is_refused_past_30_days_whatever_the_token_says(
    api: TestClient, db: Session
) -> None:
    sign_in(api, db)
    first = db.scalars(select(RefreshToken)).one()
    first.created_at = utcnow() - timedelta(days=31)  # expiry left in the future on purpose
    db.commit()
    assert api.post("/auth/refresh").status_code == 401


def test_a_new_login_starts_a_new_30_days(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    _age_session(db, timedelta(days=31))
    assert api.get("/auth/me").status_code == 401
    sign_in(api, db)
    assert api.get("/auth/me").status_code == 200


# ------------------------------------------------------------------ logout


def test_logout_ends_the_session_immediately(make_api: ApiFactory, db: Session) -> None:
    api = make_api()
    sign_in(api, db)
    access = api.cookies.get(ACCESS_COOKIE)
    assert access is not None

    response = api.post("/auth/logout")
    assert response.status_code == 204
    cleared = set_cookie_lines(response.headers)
    assert "max-age=0" in cleared[ACCESS_COOKIE]

    # A copy of the access token stops working at once, not after 15 minutes.
    assert with_cookies(api, "GET", "/auth/me", **{ACCESS_COOKIE: access}) == 401
    assert [e.event_type for e in audit_events(db)][-1] == "auth.logged_out"


def test_logout_with_only_the_access_token(make_api: ApiFactory, db: Session) -> None:
    api = make_api()
    sign_in(api, db)
    access = api.cookies.get(ACCESS_COOKIE)
    assert access is not None
    assert with_cookies(api, "POST", "/auth/logout", **{ACCESS_COOKIE: access}) == 204
    assert with_cookies(api, "GET", "/auth/me", **{ACCESS_COOKIE: access}) == 401


def test_logout_when_signed_out_is_harmless(api: TestClient) -> None:
    assert api.post("/auth/logout").status_code == 204


def test_logout_all_ends_every_session(make_api: ApiFactory, db: Session) -> None:
    laptop, phone = make_api(), make_api()
    user = sign_in(laptop, db)
    sign_in(phone, db)
    other = add_user(db, "someone.else@example.com")
    bystander = make_api()
    sign_in(bystander, db, other.email)

    assert phone.post("/auth/logout-all").status_code == 204
    assert laptop.get("/auth/me").status_code == 401
    assert laptop.post("/auth/refresh").status_code == 401
    assert phone.get("/auth/me").status_code == 401
    assert bystander.get("/auth/me").status_code == 200  # other users are untouched
    event = audit_events(db)[-1]
    assert (event.event_type, event.actor_user_id) == ("auth.logged_out_all", user.id)


def test_logout_all_requires_sign_in(api: TestClient) -> None:
    assert api.post("/auth/logout-all").status_code == 401


# ------------------------------------------------------------------ CSRF


def test_post_without_csrf_token_is_refused(make_api: ApiFactory, db: Session) -> None:
    add_user(db)
    api = make_api(csrf=False)
    response = api.post(
        "/auth/login", json={"email": "clinician@example.com", "password": PASSWORD}
    )
    assert response.status_code == 403
    assert "security token" in response.json()["detail"]
    assert db.scalar(select(RefreshToken)) is None


def test_header_without_cookie_is_refused(make_api: ApiFactory) -> None:
    api = make_api()
    api.cookies.clear()
    assert api.post("/auth/logout").status_code == 403


def test_forged_unsigned_csrf_pair_is_refused(make_api: ApiFactory) -> None:
    api = make_api(csrf=False)
    response = api.post(
        "/auth/logout",
        headers={"Cookie": f"{CSRF_COOKIE}=forged.value", CSRF_HEADER: "forged.value"},
    )
    assert response.status_code == 403


def test_get_requests_need_no_csrf_token(make_api: ApiFactory) -> None:
    assert make_api(csrf=False).get("/auth/me").status_code == 401  # 401, not 403


def test_csrf_refusal_still_carries_cors_headers(make_api: ApiFactory) -> None:
    api = make_api(csrf=False)
    response = api.post("/auth/logout", headers={"Origin": "http://localhost:3000"})
    assert response.status_code == 403
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


# ------------------------------------------------------------------ no activity (D251)


def _quiet_for(db: Session, minutes: float) -> None:
    for row in db.scalars(select(RefreshToken)):
        row.last_active_at = utcnow() - timedelta(minutes=minutes)
    db.commit()


def test_a_session_ends_on_the_server_without_activity(api: TestClient, db: Session) -> None:
    user = sign_in(api, db)
    _quiet_for(db, 31)  # the page signs out at 30; the server's own limit is a little later
    assert api.get("/auth/me").status_code == 200
    _quiet_for(db, 33)
    assert api.get("/auth/me").status_code == 401  # a copied cookie is worth nothing now
    assert api.post("/auth/activity").status_code == 401  # and cannot wake it up
    assert api.post("/auth/refresh").status_code == 401
    assert all(row.revoked_at is not None for row in db.scalars(select(RefreshToken)))
    ended = audit_events(db)[-1]
    assert (ended.event_type, ended.actor_user_id) == ("auth.logged_out", user.id)
    assert ended.details["reason"] == "no_activity"


def test_asking_again_and_renewing_do_not_count_as_activity(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    _quiet_for(db, 20)
    before = db.scalars(select(RefreshToken.last_active_at)).one()
    assert api.get("/auth/me").status_code == 200
    assert api.get("/scans").status_code == 200
    assert api.post("/auth/refresh").status_code == 204
    assert set(db.scalars(select(RefreshToken.last_active_at))) == {before}


def test_real_activity_keeps_the_session(api: TestClient, db: Session) -> None:
    sign_in(api, db)
    assert api.post("/auth/refresh").status_code == 204  # two tokens in the family
    _quiet_for(db, 29)
    assert api.post("/auth/activity").status_code == 204
    db.expire_all()
    for row in db.scalars(select(RefreshToken)):
        assert utcnow() - row.last_active_at < timedelta(minutes=1)


def test_activity_needs_a_session_and_the_csrf_header(api: TestClient) -> None:
    assert api.post("/auth/activity").status_code == 401
    assert api.post("/auth/activity", headers={"X-CSRF-Token": "wrong"}).status_code == 403


def test_a_waiting_analysis_goes_on_after_sign_out(
    make_api: ApiFactory, db: Session, redis: RedisContext, tmp_path: Path
) -> None:
    """Signed out while the scan waits; the worker analyses it, and History has the result."""
    store = FileStore(tmp_path / "storage", bytes(range(32)))
    api = make_api(storage_dir=store.root)
    user = sign_in(api, db)
    data = png()
    accepted = uploads.receive(
        db, store, redis, user=user, chunks=iter([data]), declared_bytes=len(data)
    )
    assert api.post("/auth/logout").status_code == 204
    process_scan(db, store, accepted.scan_id, two_d=FakeTwoD())
    db.expire_all()
    again = {"email": user.email, "password": PASSWORD}
    assert api.post("/auth/login", json=again).status_code == 200
    listed = api.get("/scans").json()["scans"]
    assert [(row["id"], row["status"]) for row in listed] == [(str(accepted.scan_id), "done")]

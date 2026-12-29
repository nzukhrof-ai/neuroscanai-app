"""/auth/admin: only for admins, only accounts and the log, every change confirmed and logged."""

import uuid
from collections.abc import Callable

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AuditLog, User, UserRole
from app.services import audit_view
from app.services.audit import AuditEvent, record_event, verify_chain
from tests.conftest import ApiFactory, Outbox
from tests.helpers import PASSWORD, add_user, audit_events, turn_on_2fa
from tests.test_scan_files_api import sign_in

USERS = "/auth/admin/users"
AUDIT = "/auth/admin/audit"
VERIFY = "/auth/admin/audit/verify"
Proof = Callable[[], dict[str, str]]


@pytest.fixture
def admin(api: TestClient, db: Session, settings: Settings) -> User:
    user = sign_in(api, db, "admin@example.com")
    turn_on_2fa(db, settings, user)
    user.role = UserRole.ADMIN
    db.commit()
    return user


@pytest.fixture
def proof(db: Session, settings: Settings, admin: User) -> Proof:
    """The admin's password and a fresh code. A code works once, so the last step is forgotten."""

    def build() -> dict[str, str]:
        secret = turn_on_2fa(db, settings, admin)
        admin.totp_last_step = None
        db.commit()
        return {"password": PASSWORD, "code": pyotp.TOTP(secret).now()}

    return build


def role_path(user: User) -> str:
    return f"{USERS}/{user.id}/role"


def reset_path(user: User) -> str:
    return f"{USERS}/{user.id}/reset-2fa"


def events(db: Session, kind: str) -> list[AuditLog]:
    return [entry for entry in audit_events(db) if entry.event_type == kind]


# ---------------------------------------------------------------- who may


@pytest.mark.parametrize("role", [UserRole.CLINICIAN, UserRole.RESEARCHER])
def test_other_roles_are_refused_everywhere(api: TestClient, db: Session, role: UserRole) -> None:
    user = sign_in(api, db)
    user.role = role
    db.commit()
    wrong = {"password": "wrong one", "code": "000000"}
    answers = [
        api.get(USERS),
        api.get(AUDIT),
        api.post(VERIFY),
        api.post(role_path(user), json={**wrong, "role": "researcher"}),
        api.post(reset_path(user), json=wrong),
    ]
    assert [answer.status_code for answer in answers] == [403] * 5
    db.refresh(user)
    assert (user.failed_login_count, user.role) == (0, role)


def test_signed_out_is_refused(api: TestClient) -> None:
    for answer in (api.get(USERS), api.get(AUDIT), api.post(VERIFY)):
        assert answer.status_code == 401


def test_an_admin_who_loses_the_role_is_out_at_once(
    api: TestClient, db: Session, admin: User
) -> None:
    assert api.get(USERS).status_code == 200
    admin.role = UserRole.CLINICIAN
    db.commit()
    assert api.get(USERS).status_code == 403


# ---------------------------------------------------------------- accounts


def test_the_list_shows_accounts_and_nothing_secret(
    api: TestClient, db: Session, admin: User
) -> None:
    add_user(db, "new@example.com", verified=False, role=UserRole.RESEARCHER)
    newest, oldest = api.get(USERS).json()["users"]
    assert sorted(newest) == [
        "created_at",
        "email",
        "email_confirmed",
        "id",
        "role",
        "two_factor_enabled",
    ]
    assert (newest["email"], newest["role"]) == ("new@example.com", "researcher")
    assert (newest["email_confirmed"], newest["two_factor_enabled"]) == (False, False)
    assert (oldest["role"], oldest["two_factor_enabled"]) == ("admin", True)


def test_pages_and_search(api: TestClient, db: Session, admin: User) -> None:
    for name in ("ann", "bob", "ann_b", "cy%d"):
        add_user(db, f"{name}@example.com")
    seen: list[str] = []
    after = ""
    while True:
        page = api.get(f"{USERS}?limit=2{after}").json()
        assert page["total"] == 5
        seen += [user["email"] for user in page["users"]]
        if page["next"] is None:
            break
        after = f"&after={page['next']}"
    assert len(seen) == len(set(seen)) == 5

    def found(part: str) -> set[str]:
        users = api.get(USERS, params={"email": part}).json()["users"]
        return {user["email"].split("@")[0] for user in users}

    assert found(" ANN") == {"ann", "ann_b"}
    assert found("_") == {"ann_b"}  # not a wildcard
    assert found("%") == {"cy%d"}
    assert found("' OR 1=1 --") == set()
    assert api.get(f"{USERS}?after=nonsense").status_code == 400
    assert api.get(f"{USERS}?limit=101").status_code == 422


def test_change_a_role(
    api: TestClient, db: Session, admin: User, proof: Proof, outbox: Outbox
) -> None:
    user = add_user(db)
    changed = api.post(role_path(user), json={**proof(), "role": "researcher"})
    assert (changed.status_code, changed.json()["role"]) == (200, "researcher")
    db.refresh(user)
    assert user.role is UserRole.RESEARCHER
    assert [(e.kind, e.to) for e in outbox.sent] == [("role_changed", user.email)]
    entry = events(db, "admin.role_changed")[0]
    assert entry.actor_user_id == admin.id
    assert entry.details == {
        "user": str(user.id),
        "from": "clinician",
        "to": "researcher",
        "via": "admin_page",
        "ip": "testclient",
    }
    again = api.post(role_path(user), json={**proof(), "role": "researcher"})
    assert again.status_code == 409


def test_reset_two_factor(
    api: TestClient,
    make_api: ApiFactory,
    db: Session,
    settings: Settings,
    admin: User,
    proof: Proof,
    outbox: Outbox,
) -> None:
    device = make_api()
    user = sign_in(device, db)
    assert api.post(reset_path(user), json=proof()).status_code == 409  # not on
    turn_on_2fa(db, settings, user)
    done = api.post(reset_path(user), json=proof())
    assert (done.status_code, done.json()["two_factor_enabled"]) == (200, False)
    db.refresh(user)
    assert user.totp_secret_enc is None
    assert device.get("/auth/me").status_code == 401  # signed out everywhere
    assert api.get("/auth/me").status_code == 200  # the admin is not
    assert outbox.kinds() == ["2fa_disabled"]
    entry = events(db, "admin.2fa_reset")[0]
    assert entry.actor_user_id == admin.id
    assert (entry.details["user"], entry.details["via"]) == (str(user.id), "admin_page")


def test_changes_need_the_admins_password_and_code(
    api: TestClient, db: Session, admin: User, proof: Proof
) -> None:
    user = add_user(db)
    good = proof()
    attempts = [
        {},
        {"password": PASSWORD},
        {**good, "password": "wrong one"},
        {**good, "code": "000000"},
    ]
    for bad in attempts:
        answer = api.post(role_path(user), json={**bad, "role": "researcher"})
        assert answer.status_code == 401
    db.refresh(admin)
    db.refresh(user)
    assert admin.failed_login_count == 2  # the two guesses
    assert user.role is UserRole.CLINICIAN


def test_admins_cannot_be_made_or_changed_here(
    api: TestClient, db: Session, settings: Settings, admin: User, proof: Proof
) -> None:
    user = add_user(db)
    assert api.post(role_path(user), json={**proof(), "role": "admin"}).status_code == 422
    turn_on_2fa(db, settings, user)
    user.role = UserRole.ADMIN
    db.commit()
    for target in (user, admin):
        answers = [
            api.post(role_path(target), json={**proof(), "role": "clinician"}),
            api.post(reset_path(target), json=proof()),
        ]
        for answer in answers:
            assert answer.status_code == 409
            assert "command line" in answer.json()["detail"]
        db.refresh(target)
        assert target.role is UserRole.ADMIN
        assert target.has_totp


def test_an_account_deleted_meanwhile(api: TestClient, proof: Proof) -> None:
    gone = f"{USERS}/{uuid.uuid4()}/reset-2fa"
    assert api.post(gone, json=proof()).status_code == 404


# ---------------------------------------------------------------- the log


def test_the_log_names_people_who_still_exist(api: TestClient, db: Session, admin: User) -> None:
    user, gone = add_user(db), uuid.uuid4()
    record_event(db, AuditEvent.ACCOUNT_DELETED, actor_user_id=gone, details={"scans": 1})
    record_event(
        db, AuditEvent.TWO_FACTOR_RESET, details={"user": str(user.id), "via": "command_line"}
    )
    db.commit()
    reset, deleted, login = api.get(AUDIT).json()["entries"]
    assert reset["actor"] is None
    assert reset["user"] == {"id": str(user.id), "email": user.email}
    assert reset["details"] == {"via": "command_line"}
    assert deleted["actor"] == {"id": str(gone), "email": None}
    assert (login["event"], login["actor"]["email"]) == ("auth.login_succeeded", admin.email)


def test_log_filters_and_pages(api: TestClient, db: Session, admin: User) -> None:
    user = add_user(db)
    for _ in range(3):
        record_event(db, AuditEvent.SCAN_UPLOADED, actor_user_id=user.id)
    record_event(
        db, AuditEvent.ROLE_CHANGED, actor_user_id=admin.id, details={"user": str(user.id)}
    )
    db.commit()

    def kinds(query: str) -> list[str]:
        return [entry["event"] for entry in api.get(f"{AUDIT}?{query}").json()["entries"]]

    assert kinds("group=scan") == ["scan.uploaded"] * 3
    assert kinds(f"user={user.id}") == ["admin.role_changed"] + ["scan.uploaded"] * 3
    assert kinds(f"user={user.id}&group=admin") == ["admin.role_changed"]
    first = api.get(f"{AUDIT}?group=scan&limit=2").json()
    second = api.get(f"{AUDIT}?group=scan&limit=2&before={first['next']}").json()
    ids = [entry["id"] for entry in first["entries"] + second["entries"]]
    assert ids == sorted(set(ids), reverse=True)
    assert (len(ids), second["next"]) == (3, None)
    for bad in ("group=nonsense", "user=1", "before=0", f"before={2**63}", "limit=0"):
        assert api.get(f"{AUDIT}?{bad}").status_code == 422, bad


def test_every_event_belongs_to_a_group() -> None:
    grouped = [name for names in audit_view._IN_GROUP.values() for name in names]
    assert sorted(grouped) == sorted(event.value for event in AuditEvent)


def test_looking_is_logged_but_not_every_page(api: TestClient, db: Session, admin: User) -> None:
    for _ in range(3):
        api.get(USERS)
        api.get(AUDIT)
    assert len(events(db, "admin.users_viewed")) == 1
    assert len(events(db, "admin.audit_log_viewed")) == 1


def test_verify_finds_a_changed_entry(api: TestClient, db: Session, admin: User) -> None:
    good = api.post(VERIFY).json()
    assert (good["ok"], good["entries_checked"], good["first_broken_id"]) == (True, 1, None)
    target = db.scalars(select(AuditLog.id).order_by(AuditLog.id)).first()
    # Someone with full rights on the database, who switches the trigger off first.
    db.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
    db.execute(
        text("UPDATE audit_log SET event_type = 'auth.logged_out' WHERE id = :id"), {"id": target}
    )
    db.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))
    db.expire_all()
    bad = api.post(VERIFY).json()
    assert (bad["ok"], bad["first_broken_id"]) == (False, target)
    assert [e.details["ok"] for e in events(db, "admin.audit_chain_checked")] == [True, False]


def test_verify_is_limited(api: TestClient, admin: User) -> None:
    codes = [api.post(VERIFY).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]


def test_everything_here_keeps_the_chain_whole(api: TestClient, db: Session, proof: Proof) -> None:
    user = add_user(db)
    api.post(role_path(user), json={**proof(), "role": "researcher"})
    api.get(AUDIT)
    api.post(VERIFY)
    assert verify_chain(db).ok


def test_an_admin_whose_two_factor_is_off_is_refused_everywhere(
    api: TestClient, db: Session, admin: User
) -> None:
    """The database rule that forbids this state is taken away first, in this test only (D250)."""
    db.execute(text("ALTER TABLE users DROP CONSTRAINT ck_users_admin_has_totp"))
    admin.totp_enabled_at = None
    db.commit()
    proof = {"password": PASSWORD}
    answers = [
        api.get(USERS),
        api.get(AUDIT),
        api.post(VERIFY),
        api.post(role_path(admin), json={**proof, "role": "researcher"}),
        api.post(reset_path(admin), json=proof),
    ]
    assert [answer.status_code for answer in answers] == [403] * 5
    assert {answer.json()["detail"] for answer in answers} == {
        "Turn on two-factor authentication in Settings to use the admin pages."
    }
    assert api.get("/auth/me").status_code == 200
    assert api.post("/auth/2fa/setup", json=proof).status_code == 200  # the way back in

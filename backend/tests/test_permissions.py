"""The central permission module (D49): role rules, and no role checks anywhere else."""

import re
from pathlib import Path

import pytest

from app.core import permissions
from app.core.permissions import Action, PermissionDeniedError, is_allowed, require
from app.core.time import utcnow
from app.models import User, UserRole

APP_DIR = Path(__file__).resolve().parents[1] / "app"

# Modules about accounts themselves (choosing a role at sign-up, "admins need 2FA", the admin
# command line). They decide what an account is, not who may touch which data.
ACCOUNT_MODULES = {
    "core/permissions.py",
    "models/__init__.py",
    "models/user.py",
    "schemas/admin.py",
    "schemas/auth.py",
    "api/admin.py",
    "api/auth.py",
    "api/google.py",
    "services/accounts.py",
    "services/admin_tools.py",
    "services/admin_users.py",
    "services/google_sign_in.py",
    "services/two_factor.py",
    "cli.py",
}
CLINICIAN_ONLY = {Action.VIEW_REPORT_TRAIL, Action.REVIEW_REPORT}
NOT_FOR_ALL = {
    Action.DELETE_ACCOUNT,
    Action.MANAGE_USERS,
    Action.VIEW_AUDIT_LOG,
    Action.VIEW_EVALUATIONS,
    *CLINICIAN_ONLY,
}
ROLE_USE = re.compile(r"\bUserRole\b|\.role\b")


def _user(role: UserRole, *, verified: bool = True, totp: bool | None = None) -> User:
    """Admins have two-factor on unless a test says otherwise, as in the database."""
    on = role is UserRole.ADMIN if totp is None else totp
    return User(
        email=f"{role.value}@example.com",
        password_hash="not-a-real-hash",
        role=role,
        consented_at=utcnow(),
        email_verified_at=utcnow() if verified else None,
        totp_enabled_at=utcnow() if on else None,
    )


@pytest.mark.parametrize("role", list(UserRole))
@pytest.mark.parametrize("action", [a for a in Action if a not in NOT_FOR_ALL])
def test_every_role_may_act_on_its_own_scans_today(role: UserRole, action: Action) -> None:
    user = _user(role)
    assert is_allowed(user, action)
    require(user, action)  # does not raise


@pytest.mark.parametrize("action", [Action.MANAGE_USERS, Action.VIEW_AUDIT_LOG])
def test_only_admins_see_accounts_and_the_audit_log(action: Action) -> None:
    assert is_allowed(_user(UserRole.ADMIN), action)
    assert not is_allowed(_user(UserRole.CLINICIAN), action)
    assert not is_allowed(_user(UserRole.RESEARCHER), action)


@pytest.mark.parametrize("action", [Action.MANAGE_USERS, Action.VIEW_AUDIT_LOG])
def test_an_admin_without_two_factor_gets_no_admin_page(action: Action) -> None:  # D250
    admin = _user(UserRole.ADMIN, totp=False)
    assert not is_allowed(admin, action)
    with pytest.raises(PermissionDeniedError) as info:
        require(admin, action)
    assert str(info.value) == permissions.ADMIN_NEEDS_TWO_FACTOR
    # Their own scans, and turning two-factor on again, stay possible.
    assert is_allowed(admin, Action.VIEW_SCAN)


def test_the_research_page_is_for_researchers_and_admins() -> None:  # D219
    assert is_allowed(_user(UserRole.RESEARCHER), Action.VIEW_EVALUATIONS)
    assert is_allowed(_user(UserRole.ADMIN), Action.VIEW_EVALUATIONS)
    assert not is_allowed(_user(UserRole.CLINICIAN), Action.VIEW_EVALUATIONS)
    assert not is_allowed(_user(UserRole.RESEARCHER, verified=False), Action.VIEW_EVALUATIONS)


@pytest.mark.parametrize("action", sorted(CLINICIAN_ONLY))
def test_only_clinicians_open_the_trail_and_review_reports(action: Action) -> None:
    assert is_allowed(_user(UserRole.CLINICIAN), action)
    assert not is_allowed(_user(UserRole.CLINICIAN, verified=False), action)
    assert not is_allowed(_user(UserRole.RESEARCHER), action)
    assert not is_allowed(_user(UserRole.ADMIN), action)


def test_admins_give_up_the_role_before_deleting_their_account() -> None:
    assert is_allowed(_user(UserRole.CLINICIAN), Action.DELETE_ACCOUNT)
    assert is_allowed(_user(UserRole.RESEARCHER), Action.DELETE_ACCOUNT)
    assert not is_allowed(_user(UserRole.ADMIN), Action.DELETE_ACCOUNT)


@pytest.mark.parametrize("action", list(Action))
def test_unconfirmed_accounts_may_do_nothing(action: Action) -> None:
    user = _user(UserRole.CLINICIAN, verified=False)
    assert not is_allowed(user, action)
    with pytest.raises(PermissionDeniedError) as info:
        require(user, action)
    assert info.value.action is action
    assert str(info.value) == permissions.NOT_ALLOWED


def test_an_action_missing_from_the_table_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(permissions, "_RULES", {})
    for role in UserRole:
        assert not is_allowed(_user(role), Action.UPLOAD_SCAN)


def test_a_role_left_out_of_a_rule_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        permissions, "_RULES", {Action.UPLOAD_SCAN: frozenset({UserRole.CLINICIAN})}
    )
    assert is_allowed(_user(UserRole.CLINICIAN), Action.UPLOAD_SCAN)
    assert not is_allowed(_user(UserRole.RESEARCHER), Action.UPLOAD_SCAN)
    assert not is_allowed(_user(UserRole.ADMIN), Action.UPLOAD_SCAN)


def test_no_role_checks_outside_the_permission_module() -> None:
    """New code (scans, uploads, storage, worker, inference) must ask app.core.permissions."""
    offenders = []
    for path in sorted(APP_DIR.rglob("*.py")):
        relative = path.relative_to(APP_DIR).as_posix()
        if relative in ACCOUNT_MODULES:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if ROLE_USE.search(line):
                offenders.append(f"app/{relative}:{number}: {line.strip()}")
    assert offenders == [], "role checks belong in app/core/permissions.py:\n" + "\n".join(
        offenders
    )


def test_the_allowlist_has_no_stale_entries() -> None:
    for relative in ACCOUNT_MODULES:
        assert (APP_DIR / relative).is_file(), relative

"""Owner's command-line tools: set-role and reset-2fa."""

from contextlib import nullcontext
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.cli import run
from app.core import totp
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.time import utcnow
from app.models import RecoveryCode, RefreshToken, User, UserRole
from app.services import sessions
from app.services.storage import FileStore
from app.services.two_factor import secret_context
from tests.conftest import Outbox
from tests.helpers import add_user, audit_events

ORIGIN = "http://localhost:3000"


def with_2fa(db: Session, settings: Settings, email: str = "clinician@example.com") -> User:
    user = add_user(db, email)
    cipher = FieldCipher(settings.master_key_bytes)
    user.totp_secret_enc = cipher.encrypt(
        totp.new_secret().encode(), context=secret_context(user.id)
    )
    user.totp_enabled_at = utcnow()
    db.add(RecoveryCode(user_id=user.id, code_hash=totp.hash_recovery_code("A" * 16)))
    db.commit()
    return user


def cli(db: Session, outbox: Outbox, *argv: str) -> tuple[int, list[str]]:
    printed: list[str] = []
    status = run(
        argv,
        session_factory=lambda: nullcontext(db),
        mailer=outbox,
        origin=ORIGIN,
        store=FileStore(Path("unused"), bytes(32)),  # these commands touch no files
        out=printed.append,
    )
    return status, printed


def test_unknown_email(db: Session, outbox: Outbox) -> None:
    assert cli(db, outbox, "set-role", "--email", "nobody@example.com", "--role", "admin")[0] == 1


def test_admin_needs_2fa_first(db: Session, outbox: Outbox) -> None:
    user = add_user(db)
    status, printed = cli(db, outbox, "set-role", "--email", user.email, "--role", "admin")
    assert status == 1
    assert "two-factor" in printed[0]
    db.refresh(user)
    assert user.role is UserRole.CLINICIAN
    assert outbox.sent == []


def test_make_admin(db: Session, outbox: Outbox, settings: Settings) -> None:
    user = with_2fa(db, settings)
    status, _ = cli(db, outbox, "set-role", "--email", "CLINICIAN@example.com", "--role", "admin")
    assert status == 0
    db.refresh(user)
    assert user.role is UserRole.ADMIN
    assert outbox.kinds() == ["role_changed"]
    event = audit_events(db)[-1]
    assert event.event_type == "admin.role_changed"
    assert event.details == {
        "user": str(user.id),
        "from": "clinician",
        "to": "admin",
        "via": "command_line",
    }


def test_unconfirmed_account_cannot_change_role(db: Session, outbox: Outbox) -> None:
    add_user(db, verified=False)
    status, _ = cli(
        db, outbox, "set-role", "--email", "clinician@example.com", "--role", "researcher"
    )
    assert status == 1


def test_reset_2fa(db: Session, outbox: Outbox, settings: Settings) -> None:
    user = with_2fa(db, settings)
    sessions.start_session(db, user_id=user.id, user_agent=None, secret="x" * 40)
    status, _ = cli(db, outbox, "reset-2fa", "--email", user.email)
    assert status == 0
    db.refresh(user)
    assert user.totp_enabled_at is None
    assert user.totp_secret_enc is None
    assert db.scalars(select(RecoveryCode)).all() == []
    assert all(t.revoked_at is not None for t in db.scalars(select(RefreshToken)))
    assert outbox.kinds() == ["2fa_disabled"]
    assert "administrator" in outbox.sent[0].body
    assert audit_events(db)[-1].event_type == "admin.2fa_reset"


def test_reset_2fa_refuses_an_admin(db: Session, outbox: Outbox, settings: Settings) -> None:
    user = with_2fa(db, settings)
    user.role = UserRole.ADMIN
    db.commit()
    status, printed = cli(db, outbox, "reset-2fa", "--email", user.email)
    assert status == 1
    assert "role" in printed[0]
    db.refresh(user)
    assert user.has_totp


def test_reset_2fa_when_it_is_off(db: Session, outbox: Outbox) -> None:
    add_user(db)
    assert cli(db, outbox, "reset-2fa", "--email", "clinician@example.com")[0] == 1

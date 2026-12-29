"""Owner's command-line tools (run from backend/, with the Docker services up):

  uv run python -m app.cli set-role  --email someone@example.com --role admin
  uv run python -m app.cli reset-2fa --email someone@example.com
  uv run python -m app.cli review-stats
  uv run python -m app.cli build-meshes
  uv run python -m app.cli audit-verify
  uv run python -m app.cli audit-sign --start-over

set-role:  clinician, researcher or admin. Admin needs a confirmed account with 2FA already on.
reset-2fa: turns the authenticator app off for someone who lost their phone and recovery codes,
           and signs them out everywhere. Check who is asking first (in person or by phone).
           An admin is changed to another role first.
review-stats: how many report sentences clinicians changed and how many edits were saved after a
           warning (for the thesis). Numbers only; reads, changes nothing.
build-meshes: makes the 3D view's model for finished 3D scans that have none (analysed before the
           3D view existed). New scans get it by themselves. Safe to run again.
audit-verify: checks the whole audit log, and that its newest entries are those that were signed
           (D253). Exit code 1 if anything is wrong or could not be checked.
audit-sign --start-over: signs the newest entry without comparing it with the one signed before.
           Only for a new database or a new AUDIT_HEAD_KEY: earlier changes no longer show then.
Every account change is written to the audit log and the account owner gets an email.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

from app.core.mailer import Mailer, OutgoingEmail, SmtpMailer, send_quietly
from app.models import UserRole
from app.services import admin_tools, two_factor
from app.services.accounts import find_user
from app.services.audit import verify_chain
from app.services.audit_head import AuditHead, HeadState
from app.services.mesh import build_missing
from app.services.report_review import review_counts
from app.services.storage import FileStore


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    role = commands.add_parser("set-role", help="change an account's role")
    role.add_argument("--email", required=True)
    role.add_argument("--role", required=True, choices=[r.value for r in UserRole])
    reset = commands.add_parser("reset-2fa", help="turn two-factor off for a locked-out user")
    reset.add_argument("--email", required=True)
    commands.add_parser("review-stats", help="count edited and approved reports, numbers only")
    commands.add_parser("build-meshes", help="make the 3D models of older 3D scans")
    commands.add_parser("audit-verify", help="check the audit log and its signed newest entry")
    sign = commands.add_parser("audit-sign", help="sign the newest audit entry anew")
    sign.add_argument("--start-over", required=True, action="store_true")
    return parser


def _audit_verify(db: Session, head: AuditHead, out: Callable[[str], None]) -> int:
    chain = verify_chain(db)
    if chain.ok:
        out(f"Audit log: {chain.entries_checked} entries, all fit together.")
    else:
        out(f"Audit log: CHANGED. The first entry that does not fit is {chain.first_broken_id}.")
    if not head.enabled:
        out("Signed newest entry: NOT CHECKED, AUDIT_HEAD_KEY is not set.")
        return 1
    result = head.check(db)
    if result.state is HeadState.OK and result.head is not None:
        signed = result.head
        when, since = (f"{at:%Y-%m-%d %H:%M} UTC" for at in (signed.signed_at, signed.since))
        out(
            f"Signed newest entry: fits (entry {signed.entry_id}, signed {when}, "
            f"signing since {since})."
        )
    else:
        out(f"Signed newest entry: PROBLEM, {result.state}.")
    return 0 if chain.ok and result.state is HeadState.OK else 1


def _audit_sign(db: Session, head: AuditHead, out: Callable[[str], None]) -> int:
    if not head.enabled:
        out("AUDIT_HEAD_KEY is not set.")
        return 1
    if not verify_chain(db).ok:
        out("Not signed: the audit log itself does not fit together. Run audit-verify.")
        return 1
    signed = head.sign_newest(db, start_over=True).head
    db.rollback()
    out(f"Signed entry {signed.entry_id}." if signed else "The audit log is empty.")
    return 0


def run(
    argv: Sequence[str],
    *,
    session_factory: Callable[[], AbstractContextManager[Session]],
    mailer: Mailer,
    origin: str,
    store: FileStore,
    audit_head_key: str = "",
    out: Callable[[str], None] = print,
) -> int:
    args = _parser().parse_args(argv)
    if args.command == "review-stats":
        with session_factory() as db:
            for label, count in review_counts(db).items():
                out(f"{label}: {count}")
        return 0
    if args.command in ("audit-verify", "audit-sign"):
        head = AuditHead(store.root, audit_head_key)
        with session_factory() as db:
            work = _audit_verify if args.command == "audit-verify" else _audit_sign
            return work(db, head, out)
    if args.command == "build-meshes":
        with session_factory() as db:
            built, failed = build_missing(db, store, out)
        out(f"3D models built: {built}. Not built: {failed}.")
        return 1 if failed else 0
    with session_factory() as db:
        user = find_user(db, args.email, for_update=True)
        if user is None:
            out("No account with that email address.")
            return 1
        emails: list[OutgoingEmail]
        try:
            if args.command == "set-role":
                emails = admin_tools.set_role(db, user, UserRole(args.role), origin=origin)
                message = f"Role changed to {args.role}."
            else:
                if not user.has_totp:
                    out("Two-factor authentication is not on for this account.")
                    return 1
                emails = two_factor.reset_by_administrator(db, user, origin=origin)
                message = "Two-factor authentication turned off; all sessions ended."
        except ValueError as exc:  # AdminToolError and the admin check in reset_by_administrator
            db.rollback()
            out(str(exc))
            return 1
    for email in emails:
        send_quietly(mailer, email)
    out(message)
    return 0


def main() -> int:  # pragma: no cover - wiring only; run() is tested
    from app.core.config import get_settings
    from app.db.session import make_engine

    settings = get_settings()
    engine = make_engine(str(settings.database_url))
    try:
        return run(
            sys.argv[1:],
            session_factory=lambda: Session(bind=engine),
            mailer=SmtpMailer(settings.smtp_host, settings.smtp_port, settings.mail_from),
            origin=settings.cors_origin,
            store=FileStore(settings.storage_dir, settings.master_key_bytes),
            audit_head_key=settings.audit_head_key.get_secret_value(),
        )
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

"""Owner's command-line tools (run from backend/, with the Docker services up):

  uv run python -m app.cli set-role  --email someone@example.com --role admin
  uv run python -m app.cli reset-2fa --email someone@example.com
  uv run python -m app.cli review-stats
  uv run python -m app.cli build-meshes

set-role:  clinician, researcher or admin. Admin needs a confirmed account with 2FA already on.
reset-2fa: turns the authenticator app off for someone who lost their phone and recovery codes,
           and signs them out everywhere. Check who is asking first (in person or by phone).
           An admin is changed to another role first.
review-stats: how many report sentences clinicians changed and how many edits were saved after a
           warning (for the thesis). Numbers only; reads, changes nothing.
build-meshes: makes the 3D view's model for finished 3D scans that have none (analysed before the
           3D view existed). New scans get it by themselves. Safe to run again.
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
    return parser


def run(
    argv: Sequence[str],
    *,
    session_factory: Callable[[], AbstractContextManager[Session]],
    mailer: Mailer,
    origin: str,
    store: FileStore,
    out: Callable[[str], None] = print,
) -> int:
    args = _parser().parse_args(argv)
    if args.command == "review-stats":
        with session_factory() as db:
            for label, count in review_counts(db).items():
                out(f"{label}: {count}")
        return 0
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
        )
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

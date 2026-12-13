"""Texts of the account emails. Plain text, short, no marketing tone (DESIGN.md, Copy).

Links put the token after "#", in the fragment: browsers never send the fragment to a server,
so the token does not end up in web server logs or Referer headers. The frontend page (M4)
reads it and posts it to the API.
"""

from app.core.mailer import OutgoingEmail

VERIFY_LINK_HOURS = 24
RESET_LINK_MINUTES = 30


def password_reset_email(*, to: str, origin: str, token: str) -> OutgoingEmail:
    link = f"{origin}/reset-password#token={token}"
    body = (
        "Open this link to choose a new password for NeuroScanAI:\n\n"
        f"{link}\n\n"
        f"The link works once and expires in {RESET_LINK_MINUTES} minutes. "
        "Choosing a new password signs you out on all devices.\n"
        "If you did not ask for this, you can ignore this email; your password stays the same.\n"
    )
    return OutgoingEmail(to=to, subject="Reset your password", body=body, kind="password_reset")


def password_changed_email(*, to: str, origin: str) -> OutgoingEmail:
    body = (
        "The password for your NeuroScanAI account was just changed, "
        "and you were signed out on all devices.\n\n"
        "If this was you, no action is needed.\n"
        f"If it was not you, reset your password now at {origin}/sign-in "
        "and tell your administrator.\n"
    )
    return OutgoingEmail(
        to=to, subject="Your password was changed", body=body, kind="password_changed"
    )


def verification_email(*, to: str, origin: str, token: str) -> OutgoingEmail:
    link = f"{origin}/verify-email#token={token}"
    body = (
        "Open this link to confirm your email address for NeuroScanAI:\n\n"
        f"{link}\n\n"
        f"The link works once and expires in {VERIFY_LINK_HOURS} hours.\n"
        "If you did not create a NeuroScanAI account, you can ignore this email.\n"
    )
    return OutgoingEmail(
        to=to, subject="Confirm your email address", body=body, kind="verify_email"
    )


def account_exists_email(*, to: str, origin: str) -> OutgoingEmail:
    body = (
        "Someone tried to create a NeuroScanAI account with this email address, "
        "but an account already exists.\n\n"
        f"To sign in, go to {origin}/sign-in. "
        "If you forgot your password, you can reset it on the sign-in page.\n"
        "If this was not you, you can ignore this email.\n"
    )
    return OutgoingEmail(
        to=to, subject="You already have an account", body=body, kind="account_exists"
    )


def account_locked_email(*, to: str, origin: str, minutes: int) -> OutgoingEmail:
    body = (
        f"Your NeuroScanAI account was locked for {minutes} minutes "
        "after too many failed sign-in attempts.\n\n"
        f"If this was you, wait {minutes} minutes, or reset your password at {origin}/sign-in.\n"
        "If this was not you, someone may be guessing your password. "
        "Reset your password to be safe.\n"
    )
    return OutgoingEmail(to=to, subject="Your account was locked", body=body, kind="account_locked")

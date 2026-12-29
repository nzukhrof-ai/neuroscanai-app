"""Sending through a real mail server (D256): encrypted first, then signed in, then the message."""

import smtplib
import ssl
from typing import Any

import pytest

from app.core.config import Settings
from app.core.mailer import OutgoingEmail, SmtpMailer, make_mailer, send_quietly

EMAIL = OutgoingEmail(to="a@example.com", subject="Hello", body="Text", kind="test")


class FakeServer:
    def __init__(self, calls: list[Any], tls_works: bool = True) -> None:
        self.calls, self.tls_works = calls, tls_works

    def __enter__(self) -> "FakeServer":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def starttls(self, *, context: ssl.SSLContext) -> None:
        if not self.tls_works:
            raise smtplib.SMTPNotSupportedError("no STARTTLS")
        assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
        self.calls.append("starttls")

    def login(self, username: str, password: str) -> None:
        self.calls.append(("login", username, password))

    def send_message(self, message: Any) -> None:
        self.calls.append(("send", message["From"], message["To"]))

    def close(self) -> None:
        self.calls.append("close")


def fake(monkeypatch: pytest.MonkeyPatch, calls: list[Any], tls_works: bool = True) -> None:
    def plain(host: str, port: int, timeout: float) -> FakeServer:
        calls.append(("plain", host, port))
        return FakeServer(calls, tls_works)

    def tls(host: str, port: int, timeout: float, context: ssl.SSLContext) -> FakeServer:
        assert context.verify_mode is ssl.CERT_REQUIRED and context.check_hostname
        calls.append(("tls", host, port))
        return FakeServer(calls)

    monkeypatch.setattr(smtplib, "SMTP", plain)
    monkeypatch.setattr(smtplib, "SMTP_SSL", tls)


SENT = ("send", "me@example.com", "a@example.com")


@pytest.mark.parametrize(
    ("security", "username", "expected"),
    [
        ("none", "", [("plain", "h", 25), SENT, "quit"]),
        ("starttls", "u", [("plain", "h", 25), "starttls", ("login", "u", "p"), SENT, "quit"]),
        ("tls", "u", [("tls", "h", 25), ("login", "u", "p"), SENT, "quit"]),
    ],
)
def test_the_order_of_an_email(
    monkeypatch: pytest.MonkeyPatch, security: str, username: str, expected: list[Any]
) -> None:
    calls: list[Any] = []
    fake(monkeypatch, calls)
    mailer = SmtpMailer(
        "h", 25, "me@example.com", username=username, password="p", security=security
    )
    mailer.send(EMAIL)
    assert calls == expected


def test_nothing_is_sent_when_the_server_cannot_encrypt(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    fake(monkeypatch, calls, tls_works=False)
    mailer = SmtpMailer("h", 25, "me@example.com", username="u", password="p", security="starttls")
    send_quietly(mailer, EMAIL)  # logged, not raised
    assert calls == [("plain", "h", 25), "close"]


def test_the_settings_reach_the_mailer(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    plain = make_mailer(settings)
    assert (plain._username, plain._security) == ("", "none")  # Mailpit, the default
    monkeypatch.setenv("SMTP_USERNAME", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    monkeypatch.setenv("SMTP_SECURITY", "starttls")
    real = make_mailer(Settings(_env_file=None))
    assert (real._username, real._password, real._security) == ("u", "p", "starttls")


def test_a_password_without_encryption_is_refused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    with pytest.raises(ValueError, match="SMTP_SECURITY"):
        Settings(_env_file=None)

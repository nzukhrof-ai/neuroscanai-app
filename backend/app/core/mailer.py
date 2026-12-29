"""Sending email. In development everything goes to Mailpit (http://localhost:8025);
on a server to a real mail server, signed in and encrypted (SMTP_SECURITY, D256).

Emails are sent after the response (FastAPI background tasks), so how long sending takes never
shows in the response time. Failures are logged without the address or the message body,
because the body can contain a single-use link.
"""

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from app.core.config import Settings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    body: str
    kind: str  # short label for logs, e.g. "verify_email"


class Mailer(Protocol):
    def send(self, email: OutgoingEmail) -> None: ...


class SmtpMailer:
    def __init__(
        self,
        host: str,
        port: int,
        sender: str,
        *,
        username: str = "",
        password: str = "",
        security: str = "none",
    ) -> None:
        self._host = host
        self._port = port
        self._sender = sender
        self._username = username
        self._password = password
        self._security = security

    def send(self, email: OutgoingEmail) -> None:
        message = MimeMessage()
        message["From"] = self._sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        with self._connect() as smtp:
            if self._username:
                smtp.login(self._username, self._password)
            smtp.send_message(message)

    def _connect(self) -> smtplib.SMTP:
        """The server's certificate is always checked; without encryption nothing is sent when it
        was asked for."""
        if self._security == "tls":
            return smtplib.SMTP_SSL(
                self._host,
                self._port,
                timeout=SMTP_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            )
        smtp = smtplib.SMTP(self._host, self._port, timeout=SMTP_TIMEOUT_SECONDS)
        if self._security == "starttls":
            try:
                smtp.starttls(context=ssl.create_default_context())
            except BaseException:
                smtp.close()
                raise
        return smtp


def make_mailer(settings: "Settings") -> SmtpMailer:
    return SmtpMailer(
        settings.smtp_host,
        settings.smtp_port,
        settings.mail_from,
        username=settings.smtp_username,
        password=settings.smtp_password.get_secret_value(),
        security=settings.smtp_security,
    )


def send_quietly(mailer: Mailer, email: OutgoingEmail) -> None:
    """Background-task wrapper: a mail failure is logged, never raised to the client."""
    try:
        mailer.send(email)
    except (OSError, smtplib.SMTPException):
        logger.warning("Could not send %s email", email.kind)

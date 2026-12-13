"""Sending email. In development everything goes to Mailpit (http://localhost:8025).

Emails are sent after the response (FastAPI background tasks), so how long sending takes never
shows in the response time. Failures are logged without the address or the message body,
because the body can contain a single-use link.
"""

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage as MimeMessage
from typing import Protocol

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
    def __init__(self, host: str, port: int, sender: str) -> None:
        self._host = host
        self._port = port
        self._sender = sender

    def send(self, email: OutgoingEmail) -> None:
        message = MimeMessage()
        message["From"] = self._sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.body)
        with smtplib.SMTP(self._host, self._port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.send_message(message)


def send_quietly(mailer: Mailer, email: OutgoingEmail) -> None:
    """Background-task wrapper: a mail failure is logged, never raised to the client."""
    try:
        mailer.send(email)
    except (OSError, smtplib.SMTPException):
        logger.warning("Could not send %s email", email.kind)

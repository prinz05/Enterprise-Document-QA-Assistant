"""Sending email: verification links and password resets.

* ``console`` writes the message to the server log. For local development only: anyone who can read the
  logs can read the links.
* ``smtp`` sends through your mail server.
* ``none`` sends nothing.
"""

import asyncio
import logging
import smtplib
from email.message import EmailMessage
from typing import Protocol

from app.config import Settings

logger = logging.getLogger(__name__)


class Mailer(Protocol):
    async def send(self, to: str, subject: str, body: str) -> None: ...


class ConsoleMailer:
    async def send(self, to: str, subject: str, body: str) -> None:
        logger.info("EMAIL (not sent, console mailer) to=%s subject=%r\n%s", to, subject, body)


class NullMailer:
    async def send(self, to: str, subject: str, body: str) -> None:
        logger.info("Email to %s skipped (MAIL_PROVIDER=none)", to)


class SmtpMailer:
    def __init__(self, settings: Settings):
        self.host = settings.smtp_host or ""
        self.port = settings.smtp_port
        self.user = settings.smtp_user
        self.password = settings.smtp_password
        self.sender = settings.smtp_from
        self.starttls = settings.smtp_starttls

    def _send_blocking(self, message: EmailMessage) -> None:
        with smtplib.SMTP(self.host, self.port, timeout=15) as server:
            if self.starttls:
                server.starttls()
            if self.user:
                server.login(self.user, self.password or "")
            server.send_message(message)

    async def send(self, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, to, subject
        message.set_content(body)
        try:
            await asyncio.to_thread(self._send_blocking, message)
        except Exception:  # a mail outage must never break or reveal anything to the caller
            logger.exception("Sending email to %s failed", to)


def get_mailer(settings: Settings) -> Mailer:
    if settings.mail_provider == "smtp":
        if not settings.smtp_host:
            raise ValueError("MAIL_PROVIDER=smtp requires SMTP_HOST")
        return SmtpMailer(settings)
    if settings.mail_provider == "none":
        return NullMailer()
    if settings.mail_provider == "console":
        return ConsoleMailer()
    raise ValueError(f"Unknown MAIL_PROVIDER '{settings.mail_provider}' (use console, smtp or none)")

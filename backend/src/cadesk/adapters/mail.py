"""Sending email. ConsoleMailer keeps mail in memory and logs it; SmtpMailer sends it."""

from __future__ import annotations

import logging
import smtplib
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

log = logging.getLogger("cadesk.mail")


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> str:
        """Send one message; return the provider's message id. Raise on failure."""


@dataclass
class SentMail:
    id: str
    to: str
    subject: str
    body: str


class ConsoleMailer:
    def __init__(self) -> None:
        self.sent: list[SentMail] = []

    def send(self, to: str, subject: str, body: str) -> str:
        mail = SentMail(id=f"console-{uuid.uuid4().hex[:8]}", to=to, subject=subject, body=body)
        self.sent.append(mail)
        log.info("MAIL to=%s subject=%s\n%s", to, subject, body)
        return mail.id


class SmtpMailer:
    def __init__(self, host: str, port: int, user: str, password: str, sender: str) -> None:
        self.host, self.port, self.user, self.password, self.sender = host, port, user, password, sender

    def send(self, to: str, subject: str, body: str) -> str:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        msg["Message-ID"] = f"<{uuid.uuid4().hex}@cadesk>"
        msg.set_content(body)
        with smtplib.SMTP(self.host, self.port, timeout=20) as smtp:
            smtp.starttls()
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(msg)
        return msg["Message-ID"]

"""Sending email (password reset codes) over SMTP, using only the standard library.

Configured with environment variables, so no secret lives in the code:

    SMTP_USER      the sending account, e.g. elevateplatesupport@gmail.com
    SMTP_PASSWORD  for Gmail, an "app password" (Google Account > Security >
                   2-Step Verification > App passwords), not the normal password
    SMTP_HOST      default smtp.gmail.com
    SMTP_PORT      default 587 (STARTTLS)
    EMAIL_FROM     default "Elevate Plate <SMTP_USER>"
"""

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

log = logging.getLogger(__name__)


class EmailNotConfigured(RuntimeError):
    """No SMTP account is set up, so email can't be sent."""


def is_configured() -> bool:
    return bool(os.getenv("SMTP_USER") and os.getenv("SMTP_PASSWORD"))


def send_email(to: str, subject: str, text: str) -> None:
    """Send a plain-text email. Tests replace this function."""
    if not is_configured():
        raise EmailNotConfigured("SMTP_USER and SMTP_PASSWORD aren't set")
    user = os.environ["SMTP_USER"]
    message = EmailMessage()
    message["From"] = os.getenv("EMAIL_FROM", f"Elevate Plate <{user}>")
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=15) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(user, os.environ["SMTP_PASSWORD"])
        smtp.send_message(message)
    log.info("sent email %r", subject)

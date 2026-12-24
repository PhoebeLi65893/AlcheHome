"""Sending email (password reset links, later receipts and notices).

EMAIL_BACKEND=log (the default) sends nothing. For local development and TEST_MODE the
whole message, including any link, is written to the API log, so you can click it from
`docker compose logs core-api`. Anywhere else only the fact that nothing was sent is
logged: a reset link in a production log would let anyone with log access take over accounts.

EMAIL_BACKEND=smtp sends through any SMTP service (Gmail with an app password, SendGrid,
Mailgun, Amazon SES...): SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, EMAIL_FROM.
"""

import logging
import smtplib
from email.message import EmailMessage

from app.config import get_settings

logger = logging.getLogger(__name__)

# Messages written to the log in local development, newest last. Tests read them from here.
outbox: list[dict] = []


def mask_email(address: str) -> str:
    """me@example.com -> m***@example.com, for logs."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}***@{domain}" if domain else "***"


def send(to: str, subject: str, body: str) -> bool:
    """Send a plain-text email. Returns True if it was handed to a mail server."""
    s = get_settings()
    if s.email_backend == "smtp":
        msg = EmailMessage()
        msg["From"] = s.email_from
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as server:
                if s.smtp_starttls:
                    server.starttls()
                if s.smtp_user:
                    server.login(s.smtp_user, s.smtp_password)
                server.send_message(msg)
            logger.info("Email '%s' sent to %s", subject, mask_email(to))
            return True
        except (OSError, smtplib.SMTPException) as e:
            logger.warning("Email to %s failed: %s", mask_email(to), type(e).__name__)
            return False
    if s.app_env == "local" or s.test_mode:
        outbox.append({"to": to, "subject": subject, "body": body})
        del outbox[:-50]
        logger.info("EMAIL (not sent, EMAIL_BACKEND=log) to %s: %s\n%s", to, subject, body)
    else:
        logger.warning("Email '%s' to %s NOT sent: set EMAIL_BACKEND=smtp", subject, mask_email(to))
    return False

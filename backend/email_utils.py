"""SMTP email delivery for account activation and password resets."""

import smtplib
import ssl
from email.message import EmailMessage

from backend.config import settings


class EmailDeliveryError(RuntimeError):
    """Raised when SMTP delivery is unavailable or rejected."""


def send_email(recipient: str, subject: str, body: str) -> None:
    """Send a plain-text email using the application's SMTP configuration."""
    backend = settings.email_backend.strip().lower()
    if backend not in {"", "smtp", "django.core.mail.backends.smtp.emailbackend"}:
        raise EmailDeliveryError("Unsupported EMAIL_BACKEND; use smtp or leave it blank.")

    host = settings.email_host.strip()
    username = settings.email_host_user.strip()
    password = settings.email_host_password
    if not host:
        raise EmailDeliveryError("SMTP is not configured: set EMAIL_HOST or SMTP_HOST.")
    if not username or not password:
        raise EmailDeliveryError("Set both EMAIL_HOST_USER and EMAIL_HOST_PASSWORD for authenticated SMTP.")

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.email_from or username
    message["To"] = recipient
    message.set_content(body)

    context = ssl.create_default_context()
    try:
        if settings.email_use_ssl:
            with smtplib.SMTP_SSL(host, settings.email_port, timeout=20, context=context) as server:
                if username:
                    server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, settings.email_port, timeout=20) as server:
                if settings.email_use_tls:
                    server.starttls(context=context)
                if username:
                    server.login(username, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise EmailDeliveryError("SMTP could not deliver the message.") from exc
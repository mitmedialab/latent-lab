"""Provider-agnostic transactional email sending.

The legacy helpers in ``main.py`` are hard-wired to SendGrid dynamic
templates and only run on the processing server. This module is the
generic path used by the app server (password reset, and any future
transactional mail) and works across every deployment profile:

  1. ``SENDGRID_API_KEY`` set  → SendGrid HTTP API v3 (plain JSON via
     ``requests`` — no ``sendgrid`` package needed, which keeps the
     app-server image slim).
  2. ``SMTP_HOST`` set         → stdlib ``smtplib`` against any SMTP
     relay (Mailgun, SES, a campus relay, MailHog in dev, ...).
     ``SMTP_SECURITY`` selects ``starttls`` (default), ``ssl`` or
     ``none``; ``SMTP_USER``/``SMTP_PASSWORD`` are optional for
     unauthenticated relays.
  3. Neither set               → ``send_email`` returns ``False`` and
     the caller decides on a fallback (the password-reset endpoint
     logs the reset link so local/Electron deployments still work).

Sender identity comes from ``EMAIL_FROM`` / ``EMAIL_FROM_NAME``.
"""

import os
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Optional

import requests

from ..app_registry import get_active_app
from ..utils.logging import get_logger

logger = get_logger()

SENDGRID_SEND_URL = "https://api.sendgrid.com/v3/mail/send"

# Placeholder sender for deployments that have not set EMAIL_FROM. Real
# providers reject it; set EMAIL_FROM (and optionally EMAIL_FROM_NAME) to an
# address your provider is allowed to send from.
DEFAULT_FROM_EMAIL = "no-reply@localhost"


def _product_name() -> str:
    """The branded product name for this deployment (ADR-074)."""
    return get_active_app().display_name


def _default_from_name() -> str:
    # Resolved per call, not at import, so the active app is always current.
    return f"Team @ {_product_name()}"


def email_configured() -> bool:
    """True when at least one delivery provider is configured."""
    return bool(
        os.environ.get("SENDGRID_API_KEY") or os.environ.get("SMTP_HOST")
    )


def _from_address() -> "tuple[str, str]":
    return (
        # `or`, not a .get default: compose passes EMAIL_FROM="" when unset.
        os.environ.get("EMAIL_FROM") or DEFAULT_FROM_EMAIL,
        os.environ.get("EMAIL_FROM_NAME") or _default_from_name(),
    )


def _send_via_sendgrid(
    api_key: str, to_email: str, subject: str, html: str, text: Optional[str]
) -> bool:
    from_email, from_name = _from_address()
    content = []
    # SendGrid requires text/plain before text/html.
    if text:
        content.append({"type": "text/plain", "value": text})
    content.append({"type": "text/html", "value": html})
    payload = {
        "personalizations": [{"to": [{"email": to_email}]}],
        "from": {"email": from_email, "name": from_name},
        "subject": subject,
        "content": content,
    }
    try:
        response = requests.post(
            SENDGRID_SEND_URL,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
    except requests.RequestException as e:
        logger.error(f"SendGrid request failed: {e}")
        return False
    if response.status_code >= 300:
        logger.error(
            f"SendGrid rejected email (status {response.status_code}): "
            f"{response.text[:500]}"
        )
        return False
    return True


def _send_via_smtp(
    host: str, to_email: str, subject: str, html: str, text: Optional[str]
) -> bool:
    from_email, from_name = _from_address()
    security = os.environ.get("SMTP_SECURITY", "starttls").strip().lower()
    default_port = 465 if security == "ssl" else 587
    # `or`, not a .get default: compose passes SMTP_PORT="" when unset.
    port = int(os.environ.get("SMTP_PORT") or default_port)
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASSWORD", "")

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = formataddr((from_name, from_email))
    message["To"] = to_email
    # Plain-text part first so HTML wins in capable clients.
    if text:
        message.attach(MIMEText(text, "plain"))
    message.attach(MIMEText(html, "html"))

    try:
        if security == "ssl":
            server = smtplib.SMTP_SSL(
                host, port, timeout=15, context=ssl.create_default_context()
            )
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        try:
            if security == "starttls":
                server.starttls(context=ssl.create_default_context())
            if user:
                server.login(user, password)
            server.sendmail(from_email, [to_email], message.as_string())
        finally:
            server.quit()
    except (smtplib.SMTPException, OSError) as e:
        logger.error(f"SMTP send failed: {e}")
        return False
    return True


def send_email(
    to_email: str, subject: str, html: str, text: Optional[str] = None
) -> bool:
    """Send a transactional email through the first configured provider.

    Returns ``True`` on accepted delivery, ``False`` when no provider is
    configured or the provider rejected the message (already logged).
    """
    sendgrid_api_key = os.environ.get("SENDGRID_API_KEY")
    if sendgrid_api_key:
        if _send_via_sendgrid(sendgrid_api_key, to_email, subject, html, text):
            logger.debug(f"Email '{subject}' sent to {to_email} via SendGrid")
            return True
        return False

    smtp_host = os.environ.get("SMTP_HOST")
    if smtp_host:
        if _send_via_smtp(smtp_host, to_email, subject, html, text):
            logger.debug(f"Email '{subject}' sent to {to_email} via SMTP")
            return True
        return False

    logger.debug(
        "No email provider configured (SENDGRID_API_KEY / SMTP_HOST); "
        f"email '{subject}' to {to_email} not sent"
    )
    return False


def send_password_reset_email(to_email: str, reset_url: str) -> bool:
    """Send the password-reset link email. Returns False when not sent."""
    product = _product_name()
    subject = f"Reset your {product} password"
    text = (
        f"We received a request to reset the password for your {product} "
        "account.\n\n"
        f"Open this link to choose a new password:\n{reset_url}\n\n"
        "The link expires in 1 hour and can be used once. If you didn't "
        "request this, you can safely ignore this email — your password "
        "will not change."
    )
    html = f"""\
<div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; max-width: 480px; margin: 0 auto; padding: 24px; color: #1a1a1a;">
  <h2 style="margin: 0 0 16px;">Reset your password</h2>
  <p style="margin: 0 0 16px; line-height: 1.5;">
    We received a request to reset the password for your {product} account.
  </p>
  <p style="margin: 0 0 24px;">
    <a href="{reset_url}"
       style="display: inline-block; background: #4f46e5; color: #ffffff; text-decoration: none; padding: 10px 20px; border-radius: 6px; font-weight: 600;">
      Choose a new password
    </a>
  </p>
  <p style="margin: 0 0 8px; font-size: 13px; color: #555; line-height: 1.5;">
    Or copy this link into your browser:<br>
    <a href="{reset_url}" style="color: #4f46e5; word-break: break-all;">{reset_url}</a>
  </p>
  <p style="margin: 16px 0 0; font-size: 13px; color: #555; line-height: 1.5;">
    The link expires in 1 hour and can be used once. If you didn't request
    this, you can safely ignore this email — your password will not change.
  </p>
</div>
"""
    return send_email(to_email, subject, html, text)

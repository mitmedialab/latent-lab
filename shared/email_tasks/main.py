import os
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail
from dotenv import load_dotenv
from ..utils.logging import get_logger
from .sender import _from_address, send_email

# Get logger instance
logger = get_logger()

load_dotenv()


def _base_link() -> str:
    """Public root the emailed dataset link is built on, with a trailing slash."""
    base = (
        os.environ.get("PUBLIC_BASE_URL")
        or os.environ.get("NEXTAUTH_URL")
        or "http://localhost:3000"
    ).strip().rstrip("/")
    if base.endswith("/api"):
        base = base[:-4]
    return base + "/"


MIRROR_NOTES = "algorithmic_mirror_dataset"

_MIRROR_WRAP = (
    "<div style=\"font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', "
    "Roboto, sans-serif; max-width: 480px; margin: 0 auto; padding: 24px; "
    "color: #1a1a1a;\">{body}</div>"
)


def _send_mirror_ready(to_email, link):
    """Plain "your mirror is ready" mail (Algorithmic Mirror, no template).

    The Mirror upload screen tells the visitor they can close the tab and
    will hear by email, so the mail must not depend on a SendGrid dynamic
    template: it goes through whichever provider the deployment configured
    for password resets (SendGrid or SMTP).
    """
    text = (
        "Your Algorithmic Mirror is ready.\n\n"
        f"Open it here:\n{link}\n\n"
        "You can delete it, and the files it was built from, at any time "
        "from Your mirrors."
    )
    html = _MIRROR_WRAP.format(body=f"""\
<h2 style="margin: 0 0 16px;">Your mirror is ready</h2>
<p style="margin: 0 0 24px; line-height: 1.5;">
  We finished building your Algorithmic Mirror from your watch history.
</p>
<p style="margin: 0 0 24px;">
  <a href="{link}" style="display: inline-block; background: #000; color: #fff;
     text-decoration: none; padding: 10px 20px; border-radius: 999px; font-weight: 600;">
    Open your mirror
  </a>
</p>
<p style="margin: 0; font-size: 13px; color: #555; line-height: 1.5;">
  You can delete it, and the files it was built from, at any time from
  Your mirrors.
</p>""")
    send_email(to_email, "Your Algorithmic Mirror is ready", html, text)


def _send_mirror_failed(to_email):
    link = _base_link() + "app"
    text = (
        "We couldn't finish building your Algorithmic Mirror.\n\n"
        f"Your mirrors: {link}\n\n"
        "Try uploading your exports again."
    )
    html = _MIRROR_WRAP.format(body=f"""\
<h2 style="margin: 0 0 16px;">Your mirror couldn't be built</h2>
<p style="margin: 0 0 24px; line-height: 1.5;">
  Something went wrong while we built your Algorithmic Mirror. Try uploading
  your exports again.
</p>
<p style="margin: 0;"><a href="{link}" style="color: #000;">Go to your mirrors</a></p>""")
    send_email(to_email, "Your Algorithmic Mirror couldn't be built", html, text)


def send_success_email(to_email, slug, notes):
    # The dynamic template lives in the deployment's own SendGrid account.
    template_id = (os.environ.get("SENDGRID_SUCCESS_TEMPLATE_ID") or "").strip()
    sendgrid_api_key = os.environ.get("SENDGRID_API_KEY")
    if notes == MIRROR_NOTES and not (sendgrid_api_key and template_id):
        if to_email:
            _send_mirror_ready(to_email, _base_link() + slug)
        return
    if not sendgrid_api_key:
        logger.debug("SENDGRID_API_KEY not configured, skipping success email")
        return
    if not template_id:
        logger.debug("SENDGRID_SUCCESS_TEMPLATE_ID not configured, skipping success email")
        return

    message = Mail(
        from_email=_from_address(),
        to_emails=to_email,
    )
    message.dynamic_template_data = {
        "link": _base_link() + slug,
    }
    message.template_id = template_id
    try:
        sg = SendGridAPIClient(sendgrid_api_key)
        sg.send(message)
        logger.debug(f"Success email sent to {to_email}")
    except Exception as e:
        logger.error(f"Failed to send success email: {str(e)}")



def send_error_email(to_email, notes=None):
    sendgrid_api_key = os.environ.get("SENDGRID_API_KEY")
    template_id = (os.environ.get("SENDGRID_ERROR_TEMPLATE_ID") or "").strip()
    if notes == MIRROR_NOTES and not (sendgrid_api_key and template_id):
        if to_email:
            _send_mirror_failed(to_email)
        return
    if not sendgrid_api_key:
        logger.debug("SENDGRID_API_KEY not configured, skipping error email")
        return
    if not template_id:
        logger.debug("SENDGRID_ERROR_TEMPLATE_ID not configured, skipping error email")
        return

    message = Mail(
        from_email=_from_address(),
        to_emails=to_email,
    )
    message.template_id = template_id
    try:
        sg = SendGridAPIClient(sendgrid_api_key)
        sg.send(message)
        logger.debug(f"Error email sent to {to_email}")
    except Exception as e:
        logger.error(f"Failed to send error email: {str(e)}")

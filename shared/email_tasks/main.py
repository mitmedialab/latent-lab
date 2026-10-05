import os
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import Mail
from dotenv import load_dotenv
from ..utils.logging import get_logger
from .sender import _from_address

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


def send_success_email(to_email, slug, notes):
    # Check if SendGrid API key is configured
    sendgrid_api_key = os.environ.get("SENDGRID_API_KEY")
    if not sendgrid_api_key:
        logger.debug("SENDGRID_API_KEY not configured, skipping success email")
        return
    # The dynamic template lives in the deployment's own SendGrid account.
    template_id = (os.environ.get("SENDGRID_SUCCESS_TEMPLATE_ID") or "").strip()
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



def send_error_email(to_email):
    # Check if SendGrid API key is configured
    sendgrid_api_key = os.environ.get("SENDGRID_API_KEY")
    if not sendgrid_api_key:
        logger.debug("SENDGRID_API_KEY not configured, skipping error email")
        return
    template_id = (os.environ.get("SENDGRID_ERROR_TEMPLATE_ID") or "").strip()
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

"""Dataset ready / failed emails for Algorithmic Mirror.

The Mirror upload screen says "we'll email you when it's ready", so a Mirror
build must mail through whichever provider the deployment configured
(SendGrid or SMTP) even without the SendGrid dynamic templates the legacy
emails use. Other datasets keep the template-only behaviour.
"""

import pytest

from shared.email_tasks import main as emails

MIRROR = "algorithmic_mirror_dataset"


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setattr(
        emails, "send_email", lambda to, subject, html, text=None: calls.append((to, subject, html, text)) or True
    )
    for k in ("SENDGRID_API_KEY", "SENDGRID_SUCCESS_TEMPLATE_ID", "SENDGRID_ERROR_TEMPLATE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://mirror.example.org")
    return calls


def test_mirror_ready_mail_without_templates(sent):
    emails.send_success_email("you@example.com", "rapid-umbrella", MIRROR)
    assert len(sent) == 1
    to, subject, html, text = sent[0]
    assert to == "you@example.com"
    assert subject == "Your Algorithmic Mirror is ready"
    assert "https://mirror.example.org/rapid-umbrella" in html
    assert "https://mirror.example.org/rapid-umbrella" in text


def test_mirror_failed_mail_without_templates(sent):
    emails.send_error_email("you@example.com", MIRROR)
    assert [s[1] for s in sent] == ["Your Algorithmic Mirror couldn't be built"]
    assert "https://mirror.example.org/app" in sent[0][3]


def test_other_datasets_stay_template_only(sent):
    emails.send_success_email("you@example.com", "slug", None)
    emails.send_error_email("you@example.com")
    assert sent == []


def test_mirror_uses_the_template_when_one_is_set(sent, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test")
    monkeypatch.setenv("SENDGRID_SUCCESS_TEMPLATE_ID", "d-123")
    used = []

    class FakeClient:
        def __init__(self, key):
            pass

        def send(self, message):
            used.append(message.template_id)

    monkeypatch.setattr(emails, "SendGridAPIClient", FakeClient)
    emails.send_success_email("you@example.com", "slug", MIRROR)
    assert sent == []
    assert len(used) == 1


def test_no_owner_email_sends_nothing(sent):
    emails.send_success_email(None, "slug", MIRROR)
    assert sent == []

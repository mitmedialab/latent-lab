"""Transactional email copy follows the active branded app (ADR-074)."""

import pytest

from shared.email_tasks import sender


@pytest.mark.parametrize(
    ("slug", "product"),
    [("platform", "Latent Lab"), ("mirror", "Algorithmic Mirror"), ("filescape", "filescape")],
)
def test_default_from_name_follows_active_app(monkeypatch, slug, product):
    monkeypatch.setenv("LATENTLAB_APP", slug)
    monkeypatch.delenv("EMAIL_FROM_NAME", raising=False)
    _, from_name = sender._from_address()
    assert from_name == f"Team @ {product}"


def test_explicit_from_name_still_wins(monkeypatch):
    monkeypatch.setenv("LATENTLAB_APP", "mirror")
    monkeypatch.setenv("EMAIL_FROM_NAME", "Ops")
    assert sender._from_address()[1] == "Ops"


def test_password_reset_copy_names_the_active_product(monkeypatch):
    monkeypatch.setenv("LATENTLAB_APP", "mirror")
    captured = {}

    def fake_send(to_email, subject, html, text=None):
        captured.update(subject=subject, html=html, text=text)
        return True

    monkeypatch.setattr(sender, "send_email", fake_send)
    assert sender.send_password_reset_email("a@b.c", "https://x/reset?t=1")
    assert captured["subject"] == "Reset your Algorithmic Mirror password"
    assert "Algorithmic Mirror account" in captured["text"]
    assert "Algorithmic Mirror account" in captured["html"]
    assert "Latent Lab" not in captured["subject"] + captured["text"] + captured["html"]

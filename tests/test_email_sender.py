"""Unit tests for shared/email_tasks/sender.py (ADR-063).

Exercises the provider chain (SendGrid HTTP API → SMTP → unconfigured)
with both transports faked out, so no network is touched. The module is
loaded via importlib with the ``shared`` package stubbed to avoid the
heavy ``shared/__init__`` import graph (same approach as the device
smoke tests).
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest


@pytest.fixture(scope="module")
def sender():
    pytest.importorskip("requests")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.email_sender")
    sys.modules["shared.utils.logging"] = log_stub
    sys.modules.setdefault(
        "shared.email_tasks", types.ModuleType("shared.email_tasks")
    )

    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    spec = importlib.util.spec_from_file_location(
        "shared.email_tasks.sender",
        os.path.join(repo_root, "shared", "email_tasks", "sender.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.email_tasks.sender"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in (
        "SENDGRID_API_KEY",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "SMTP_SECURITY",
        "EMAIL_FROM",
        "EMAIL_FROM_NAME",
    ):
        monkeypatch.delenv(var, raising=False)


# ---------------------------------------------------------------------------
# Unconfigured
# ---------------------------------------------------------------------------


def test_unconfigured_returns_false(sender):
    assert sender.email_configured() is False
    assert sender.send_email("a@b.c", "subj", "<b>x</b>") is False


def test_configured_flags(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.x")
    assert sender.email_configured() is True
    monkeypatch.delenv("SENDGRID_API_KEY")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    assert sender.email_configured() is True


# ---------------------------------------------------------------------------
# SendGrid HTTP API path
# ---------------------------------------------------------------------------


class _FakeResponse:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


def test_sendgrid_success_payload(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test-key")
    monkeypatch.setenv("EMAIL_FROM", "noreply@example.org")
    monkeypatch.setenv("EMAIL_FROM_NAME", "Example App")

    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "json": json, "headers": headers})
        return _FakeResponse(202)

    monkeypatch.setattr(sender.requests, "post", fake_post)

    ok = sender.send_email("to@example.com", "Hello", "<p>hi</p>", "hi")
    assert ok is True
    assert len(calls) == 1
    call = calls[0]
    assert call["url"] == sender.SENDGRID_SEND_URL
    assert call["headers"]["Authorization"] == "Bearer SG.test-key"
    payload = call["json"]
    assert payload["personalizations"][0]["to"] == [{"email": "to@example.com"}]
    assert payload["from"] == {"email": "noreply@example.org", "name": "Example App"}
    assert payload["subject"] == "Hello"
    # SendGrid requires text/plain to come before text/html.
    assert [c["type"] for c in payload["content"]] == ["text/plain", "text/html"]


def test_sendgrid_rejection_returns_false(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test-key")
    monkeypatch.setattr(
        sender.requests, "post", lambda *a, **kw: _FakeResponse(401, "denied")
    )
    assert sender.send_email("to@example.com", "s", "<p>x</p>") is False


def test_sendgrid_network_error_returns_false(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test-key")

    def boom(*a, **kw):
        raise sender.requests.ConnectionError("no route")

    monkeypatch.setattr(sender.requests, "post", boom)
    assert sender.send_email("to@example.com", "s", "<p>x</p>") is False


def test_sendgrid_takes_precedence_over_smtp(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test-key")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    used = {"sendgrid": False, "smtp": False}
    monkeypatch.setattr(
        sender.requests,
        "post",
        lambda *a, **kw: (used.__setitem__("sendgrid", True), _FakeResponse(202))[1],
    )

    class _NoSmtp:
        def __init__(self, *a, **kw):
            used["smtp"] = True
            raise AssertionError("SMTP must not be used when SendGrid is set")

    monkeypatch.setattr(sender.smtplib, "SMTP", _NoSmtp)
    assert sender.send_email("to@example.com", "s", "<p>x</p>") is True
    assert used == {"sendgrid": True, "smtp": False}


# ---------------------------------------------------------------------------
# SMTP path
# ---------------------------------------------------------------------------


class _FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port
        self.context = context
        self.starttls_called = False
        self.login_args = None
        self.sendmail_args = None
        self.quit_called = False
        type(self).instances.append(self)

    def starttls(self, context=None):
        self.starttls_called = True

    def login(self, user, password):
        self.login_args = (user, password)

    def sendmail(self, from_addr, to_addrs, msg):
        self.sendmail_args = (from_addr, to_addrs, msg)

    def quit(self):
        self.quit_called = True


@pytest.fixture(autouse=True)
def reset_fake_smtp():
    _FakeSMTP.instances = []


def test_smtp_starttls_default(sender, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USER", "mailer")
    monkeypatch.setenv("SMTP_PASSWORD", "hunter2")
    monkeypatch.setenv("EMAIL_FROM", "noreply@example.org")
    monkeypatch.setattr(sender.smtplib, "SMTP", _FakeSMTP)

    ok = sender.send_email("to@example.com", "Subj", "<p>x</p>", "x")
    assert ok is True
    (smtp,) = _FakeSMTP.instances
    assert (smtp.host, smtp.port) == ("smtp.example.com", 587)
    assert smtp.starttls_called is True
    assert smtp.login_args == ("mailer", "hunter2")
    from_addr, to_addrs, raw = smtp.sendmail_args
    assert from_addr == "noreply@example.org"
    assert to_addrs == ["to@example.com"]
    assert "Subj" in raw
    assert smtp.quit_called is True


def test_smtp_ssl_variant(sender, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_SECURITY", "ssl")
    monkeypatch.setattr(sender.smtplib, "SMTP_SSL", _FakeSMTP)

    assert sender.send_email("to@example.com", "s", "<p>x</p>") is True
    (smtp,) = _FakeSMTP.instances
    assert (smtp.host, smtp.port) == ("smtp.example.com", 465)
    assert smtp.starttls_called is False
    assert smtp.login_args is None  # no SMTP_USER → no login


def test_smtp_failure_returns_false(sender, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")

    class _Boom:
        def __init__(self, *a, **kw):
            raise OSError("connection refused")

    monkeypatch.setattr(sender.smtplib, "SMTP", _Boom)
    assert sender.send_email("to@example.com", "s", "<p>x</p>") is False


# ---------------------------------------------------------------------------
# Password reset email wrapper
# ---------------------------------------------------------------------------


def test_password_reset_email_contains_link(sender, monkeypatch):
    monkeypatch.setenv("SENDGRID_API_KEY", "SG.test-key")
    captured = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeResponse(202)

    monkeypatch.setattr(sender.requests, "post", fake_post)

    url = "https://ll.example.com/reset-password?token=abc&email=a%40b.c"
    assert sender.send_password_reset_email("a@b.c", url) is True
    contents = {c["type"]: c["value"] for c in captured["json"]["content"]}
    assert url in contents["text/plain"]
    assert url in contents["text/html"]
    assert "1 hour" in contents["text/plain"]

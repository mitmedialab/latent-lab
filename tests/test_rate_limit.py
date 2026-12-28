"""The app server's in-process sliding-window limiter (app_server/rate_limit.py).

Pure: the limiter class is driven with an injected clock, and the FastAPI
dependency is mounted on a throwaway app so the 429 / Retry-After contract
and the X-Forwarded-For keying are pinned at the request layer.
"""

from __future__ import annotations

import importlib.util
import os
import sys

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture(scope="module")
def rl():
    """The module loaded by path, so this test needs no sys.path games and
    owns a registry nobody else's limiters live in."""
    spec = importlib.util.spec_from_file_location(
        "rate_limit_under_test", os.path.join(REPO, "app_server", "rate_limit.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ── SlidingWindowLimiter ──


def test_allows_limit_hits_then_refuses_until_the_window_slides(rl):
    clock = _Clock()
    lim = rl.SlidingWindowLimiter(3, 60, clock=clock)
    # Three hits at t=1000, 1010, 1020 fill the window.
    for _ in range(3):
        assert lim.check("a") == (True, 0.0)
        clock.t += 10
    # t=1030: refused, and the oldest hit (t=1000) frees its slot at t=1060.
    allowed, retry = lim.check("a")
    assert allowed is False
    assert retry == pytest.approx(30.0)
    # A refused hit is not recorded: retrying does not extend the lockout.
    clock.t += 15
    allowed, retry = lim.check("a")
    assert allowed is False and retry == pytest.approx(15.0)
    # t=1060.001: exactly the one oldest hit has left the window.
    clock.t += 15.001
    assert lim.check("a") == (True, 0.0)
    allowed, retry = lim.check("a")
    assert allowed is False and retry == pytest.approx(10.0, abs=0.01)


def test_keys_are_independent_and_remaining_counts_down(rl):
    lim = rl.SlidingWindowLimiter(2, 60, clock=_Clock())
    assert lim.remaining("a") == 2
    assert lim.check("a")[0] and lim.check("b")[0]
    assert lim.remaining("a") == 1 and lim.remaining("b") == 1
    assert lim.check("a")[0] and not lim.check("a")[0]
    assert lim.remaining("a") == 0 and lim.remaining("b") == 1


def test_reset_clears_one_key_or_all(rl):
    lim = rl.SlidingWindowLimiter(1, 60, clock=_Clock())
    lim.check("a"); lim.check("b")
    lim.reset("a")
    assert lim.check("a")[0] is True and lim.check("b")[0] is False
    lim.reset()
    assert lim.check("b")[0] is True


def test_idle_keys_are_evicted_past_max_keys(rl):
    clock = _Clock()
    lim = rl.SlidingWindowLimiter(5, 10, clock=clock, max_keys=3)
    for k in "abc":
        lim.check(k)
    clock.t += 11  # every hit so far is outside the window
    lim.check("d")  # 4 keys > max_keys → idle ones go
    assert set(lim._hits) == {"d"}


def test_rejects_nonsense_parameters(rl):
    with pytest.raises(ValueError):
        rl.SlidingWindowLimiter(0, 60)
    with pytest.raises(ValueError):
        rl.SlidingWindowLimiter(1, 0)


# ── client_ip ──


def _request(headers=None, host="10.0.0.1"):
    from starlette.requests import Request

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        "client": (host, 1234) if host else None,
        "query_string": b"",
    }
    return Request(scope)


def test_client_ip_prefers_first_forwarded_hop_else_peer(rl):
    assert rl.client_ip(_request()) == "10.0.0.1"
    assert rl.client_ip(_request({"X-Forwarded-For": "203.0.113.9, 10.0.0.2"})) == "203.0.113.9"
    assert rl.client_ip(_request({"X-Forwarded-For": " , 203.0.113.9"})) == "203.0.113.9"
    assert rl.client_ip(_request({"X-Forwarded-For": ""})) == "10.0.0.1"
    assert rl.client_ip(_request(host=None)) == "unknown"


# ── the dependency on a real app ──


@pytest.fixture()
def app_client(rl, monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.delenv(rl.DISABLE_ENV, raising=False)
    app = FastAPI()

    @app.get("/limited", dependencies=[Depends(rl.rate_limited("test-limited", 2, 60))])
    def limited():
        return {"ok": True}

    @app.get("/other", dependencies=[Depends(rl.rate_limited("test-other", 1, 60))])
    def other():
        return {"ok": True}

    rl.reset_all()
    return TestClient(app)


def test_dependency_answers_429_with_retry_after(app_client):
    assert app_client.get("/limited").status_code == 200
    assert app_client.get("/limited").status_code == 200
    r = app_client.get("/limited")
    assert r.status_code == 429
    assert r.headers["Retry-After"].isdigit() and int(r.headers["Retry-After"]) >= 1
    assert "retry" in r.json()["detail"].lower()
    # A different limiter name is a different budget.
    assert app_client.get("/other").status_code == 200
    assert app_client.get("/other").status_code == 429


def test_dependency_keys_on_forwarded_for(app_client):
    for ip in ("203.0.113.1", "203.0.113.2"):
        h = {"X-Forwarded-For": ip}
        assert app_client.get("/limited", headers=h).status_code == 200
        assert app_client.get("/limited", headers=h).status_code == 200
        assert app_client.get("/limited", headers=h).status_code == 429


def test_dependency_honours_kill_switch(app_client, rl, monkeypatch):
    monkeypatch.setenv(rl.DISABLE_ENV, "off")
    assert all(app_client.get("/limited").status_code == 200 for _ in range(5))


def test_registry_shares_a_limiter_per_name(rl):
    a = rl.get_limiter("shared-name", 3, 60)
    b = rl.get_limiter("shared-name", 99, 1)
    assert a is b and a.limit == 3

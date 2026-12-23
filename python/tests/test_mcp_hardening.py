"""The two hardening rules of the MCP client's local footprint.

* ``CredentialsStore`` creates its file with mode 0600 from the first byte
  (``O_CREAT | O_EXCL``), keeps the directory private and survives a stale
  temp file.
* ``LatentLabClient`` refuses to carry an API key over plain ``http://`` to
  any host but this machine unless ``LATENTLAB_ALLOW_INSECURE_HTTP`` is set.

Run with ``python -m pytest python/`` from the repository root (needs
``httpx`` and ``pydantic``; the ``mcp`` package is not imported here).
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from latentlab.mcp.client import (  # noqa: E402
    ALLOW_INSECURE_HTTP_ENV,
    LatentLabClient,
    check_api_url,
)
from latentlab.mcp.storage import CredentialsStore, StoredCredential  # noqa: E402


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_credentials_file_is_private_from_creation(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "umask", lambda m: 0)  # the mode must not depend on the umask
    os.umask(0)
    store = CredentialsStore(tmp_path / "cfg" / "latentlab" / "credentials.json")
    store.put(StoredCredential(api_url="https://a.example", api_key="lk_live_" + "0" * 32))

    assert _mode(store.path) == 0o600
    assert _mode(store.path.parent) == 0o700
    assert not store.path.with_suffix(".tmp").exists()
    assert json.loads(store.path.read_text())["https://a.example"]["api_key"].startswith("lk_live_")


def test_save_replaces_a_stale_temp_file_and_tightens_an_old_file(tmp_path):
    path = tmp_path / "credentials.json"
    path.write_text("{}")
    os.chmod(path, 0o644)  # written by an older version under the default umask
    stale = path.with_suffix(".tmp")
    stale.write_text("garbage")

    store = CredentialsStore(path)
    store.put(StoredCredential(api_url="https://b.example/", api_key="k"))

    assert _mode(path) == 0o600
    assert not stale.exists()
    assert store.get("https://b.example").api_key == "k"
    assert store.delete("https://b.example") is True
    assert store.get("https://b.example") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://deploy.example.com",
        "https://deploy.example.com/",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://127.0.0.2:8000",
        "http://[::1]:8000",
        "http://latentlab.localhost:8000",
    ],
)
def test_check_api_url_accepts_https_and_local_http(url):
    assert check_api_url(url, environ={}) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://deploy.example.com",
        "http://10.0.0.5:8000",
        "http://192.168.1.20",
        "http://localhost.example.com",
    ],
)
def test_check_api_url_refuses_remote_plain_http_unless_opted_in(url):
    with pytest.raises(ValueError, match="plain http"):
        check_api_url(url, environ={})
    assert check_api_url(url, environ={ALLOW_INSECURE_HTTP_ENV: "1"}) == url
    assert check_api_url(url, environ={ALLOW_INSECURE_HTTP_ENV: "true"}) == url
    with pytest.raises(ValueError):
        check_api_url(url, environ={ALLOW_INSECURE_HTTP_ENV: "0"})


@pytest.mark.parametrize("url", ["", "deploy.example.com", "ftp://deploy.example.com", "javascript:alert(1)"])
def test_check_api_url_rejects_non_http_urls(url):
    with pytest.raises(ValueError, match="http\\(s\\) URL"):
        check_api_url(url, environ={})


def test_client_applies_the_rule_to_env_and_argument(monkeypatch, tmp_path):
    store = CredentialsStore(tmp_path / "credentials.json")
    monkeypatch.delenv(ALLOW_INSECURE_HTTP_ENV, raising=False)
    monkeypatch.setenv("LATENTLAB_API_URL", "http://deploy.example.com")
    with pytest.raises(ValueError, match="plain http"):
        LatentLabClient(store=store)
    assert LatentLabClient(api_url="https://deploy.example.com/", store=store).api_url == "https://deploy.example.com"
    monkeypatch.setenv(ALLOW_INSECURE_HTTP_ENV, "yes")
    assert LatentLabClient(store=store).api_url == "http://deploy.example.com"
    monkeypatch.delenv("LATENTLAB_API_URL")
    monkeypatch.delenv(ALLOW_INSECURE_HTTP_ENV)
    assert LatentLabClient(store=store).api_url == "http://localhost:8000"

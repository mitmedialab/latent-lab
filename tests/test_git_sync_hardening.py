"""``processing_server/git_sync.py`` never lets a dataset row drive git's
argv or leak its token:

- ``validate_source_ref``: the branch / tag a dataset names must look
  like a ref (``git check-ref-format --branch``'s grammar) — a leading
  ``-`` (an option), ``..``, ``@{``, ``.lock`` or odd characters are
  refused at construction, before any git runs;
- every ``fetch`` / ``clone`` puts ``--`` before the URL and refspec;
- the access token authenticates through the environment
  (``GIT_CONFIG_*`` → a URL-scoped ``http.<origin>.extraheader``), never
  through the URL in argv, and the stored remote keeps the plain URL.

Loads git_sync with the same minimal ``shared`` shim as
test_git_sync_lost_sha.py.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import os
import sys
import types

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_git_sync(monkeypatch):
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    shared_pkg = types.ModuleType("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
    monkeypatch.setitem(sys.modules, "shared", shared_pkg)
    utils_pkg = types.ModuleType("shared.utils")
    utils_pkg.__path__ = [os.path.join(REPO_ROOT, "shared", "utils")]
    monkeypatch.setitem(sys.modules, "shared.utils", utils_pkg)
    for name, rel in (
        ("shared.utils.logging", os.path.join("shared", "utils", "logging.py")),
        ("shared.git_source", os.path.join("shared", "git_source.py")),
    ):
        spec = importlib.util.spec_from_file_location(name, os.path.join(REPO_ROOT, rel))
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, mod)
        spec.loader.exec_module(mod)
    spec = importlib.util.spec_from_file_location("git_sync", os.path.join(REPO_ROOT, "processing_server", "git_sync.py"))
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "git_sync", mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("ref", ["main", "release/2.0", "v1.2.3", "feature-x_y", "a.b", "0main"])
def test_valid_refs_pass(monkeypatch, ref):
    git_sync = _load_git_sync(monkeypatch)
    assert git_sync.validate_source_ref(ref) == ref


@pytest.mark.parametrize(
    "ref",
    ["", "   ", "-main", "--upload-pack=touch /tmp/x", "a..b", "a//b", "@{upstream}", "main@{1}", "x.lock",
     "a/.hidden", "main/", "main.", "sp ace", "tab\tbed", "semi;colon", "~1", "^HEAD", "co:lon", "back\\slash",
     "quest?ion", "star*", "br[acket", "../../etc"],
)
def test_option_like_and_malformed_refs_are_refused(monkeypatch, ref):
    git_sync = _load_git_sync(monkeypatch)
    with pytest.raises(ValueError):
        git_sync.validate_source_ref(ref)
    with pytest.raises(ValueError):
        git_sync.GitRepoSync(dataset_id=1, source_url="https://github.com/x/y.git", source_ref=ref)


def test_token_travels_in_the_environment_not_argv(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    calls = []

    async def fake_run_git(args, cwd=None, log_args=None, timeout=None, env=None):
        calls.append((list(args), dict(env or {})))
        return ""

    monkeypatch.setattr(git_sync, "_run_git", fake_run_git)
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path))
    sync = git_sync.GitRepoSync(
        dataset_id=9, source_url="https://github.com/example/repo.git", source_ref="main", auth_token="secret-token",
    )
    asyncio.run(sync._ensure_cloned_locked())  # no .git yet → clone
    asyncio.run(sync._fetch_and_checkout())

    clone = next(c for c in calls if c[0][0] == "clone")
    fetch = next(c for c in calls if c[0][0] == "fetch")
    for args, env in (clone, fetch):
        assert "secret-token" not in " ".join(args)
        assert "--" in args and args[args.index("--") + 1] == "https://github.com/example/repo.git"
        assert env["GIT_CONFIG_COUNT"] == "1"
        assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
        expected = base64.b64encode(b"x-access-token:secret-token").decode()
        assert env["GIT_CONFIG_VALUE_0"] == f"Authorization: Basic {expected}"
    # The clone's ref comes after --branch and before --; the stored remote is the plain URL.
    assert clone[0][clone[0].index("--branch") + 1] == "main"
    set_url = next(c for c in calls if c[0][:2] == ["remote", "set-url"])
    assert set_url[0][-1] == "https://github.com/example/repo.git"
    assert fetch[0][-1] == "main"


def test_no_token_and_non_https_urls_get_no_auth_env(monkeypatch):
    git_sync = _load_git_sync(monkeypatch)
    assert git_sync._auth_env("https://github.com/x/y.git", None) == {}
    assert git_sync._auth_env("git@github.com:x/y.git", "tok") == {}
    assert git_sync._auth_env("http://insecure.example/x.git", "tok") == {}
    env = git_sync._auth_env("https://gitlab.example:8443/x/y.git", "tok")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://gitlab.example:8443/.extraheader"

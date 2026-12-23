"""GDriveSourceAdapter sync logic — manifest diff (new/modified/deleted)
and native-export target resolution — with all Drive network calls
mocked. No google-auth / requests / network involved.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_adapter(monkeypatch, repos_root):
    """Import google_drive_adapter with a minimal `shared` shim and a
    GIT_REPOS_PATH pointed at a temp dir."""
    monkeypatch.setenv("GIT_REPOS_PATH", repos_root)
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)

    shared_pkg = types.ModuleType("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
    monkeypatch.setitem(sys.modules, "shared", shared_pkg)

    utils_pkg = types.ModuleType("shared.utils")
    utils_pkg.__path__ = [os.path.join(REPO_ROOT, "shared", "utils")]
    monkeypatch.setitem(sys.modules, "shared.utils", utils_pkg)
    log_spec = importlib.util.spec_from_file_location(
        "shared.utils.logging",
        os.path.join(REPO_ROOT, "shared", "utils", "logging.py"),
    )
    log_mod = importlib.util.module_from_spec(log_spec)
    monkeypatch.setitem(sys.modules, "shared.utils.logging", log_mod)
    log_spec.loader.exec_module(log_mod)

    ls_spec = importlib.util.spec_from_file_location(
        "shared.live_sources",
        os.path.join(REPO_ROOT, "shared", "live_sources.py"),
    )
    ls_mod = importlib.util.module_from_spec(ls_spec)
    monkeypatch.setitem(sys.modules, "shared.live_sources", ls_mod)
    ls_spec.loader.exec_module(ls_mod)

    spec = importlib.util.spec_from_file_location(
        "google_drive_adapter",
        os.path.join(
            REPO_ROOT, "processing_server", "live_sources",
            "google_drive_adapter.py",
        ),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "google_drive_adapter", mod)
    spec.loader.exec_module(mod)
    return mod


def _make_adapter(mod, *, export_native=True, is_processable=None):
    return mod.GDriveSourceAdapter(
        dataset_id=7,
        source_url="https://drive.google.com/drive/folders/FOLDER1234567890",
        refresh_token="rt",
        export_native=export_native,
        is_processable=is_processable
        or (lambda p: p.lower().endswith((".pdf", ".txt", ".csv"))),
    )


def _mock_drive(adapter, entries):
    """Wire an adapter so list returns `entries`, token is a stub, and
    downloads just touch the destination file."""
    adapter._valid_access_token = lambda *a, **k: "tok"
    adapter._list_folder_blocking = lambda: entries

    def _dl(entry, dest_abs):
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        with open(dest_abs, "w") as f:
            f.write(entry["version"])

    adapter._download_blocking = _dl


def _entry(fid, filename, version, export_mime=None, name=None):
    return {
        "id": fid,
        "name": name or filename,
        "mimeType": "application/pdf" if export_mime is None else "application/vnd.google-apps.document",
        "version": version,
        "filename": filename,
        "export_mime": export_mime,
    }


def test_first_sync_emits_all_new(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    _mock_drive(a, [_entry("a", "one.pdf", "v1"), _entry("b", "two.pdf", "v1")])

    new, mod_, deleted, token, *_ = a._sync_to_disk_blocking()

    assert len(new) == 2 and not mod_ and not deleted
    assert all(os.path.exists(p) for p in new)
    assert token  # stable hash present


def test_second_sync_detects_modified_new_deleted(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    _mock_drive(a, [_entry("a", "one.pdf", "v1"), _entry("b", "two.pdf", "v1")])
    a._sync_to_disk_blocking()

    # a changes version, b disappears, c appears.
    _mock_drive(a, [_entry("a", "one.pdf", "v2"), _entry("c", "three.pdf", "v1")])
    new, modified, deleted, *_ = a._sync_to_disk_blocking()

    assert [os.path.basename(os.path.dirname(p)) for p in new] == ["c"]
    assert [os.path.basename(os.path.dirname(p)) for p in modified] == ["a"]
    assert [os.path.basename(os.path.dirname(p)) for p in deleted] == ["b"]
    # Deleted file was removed from disk.
    assert not any(os.path.exists(p) for p in deleted)


def test_token_stable_when_unchanged(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    entries = [_entry("a", "one.pdf", "v1")]
    _mock_drive(a, entries)
    _, _, _, t1, *_ = a._sync_to_disk_blocking()
    _mock_drive(a, entries)
    new, modified, deleted, t2, *_ = a._sync_to_disk_blocking()
    assert t1 == t2
    assert not new and not modified and not deleted


def test_redownload_when_local_file_missing(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    entries = [_entry("a", "one.pdf", "v1")]
    _mock_drive(a, entries)
    new, *_ = a._sync_to_disk_blocking()
    os.remove(new[0])  # simulate disk loss

    _mock_drive(a, entries)
    new2, modified2, deleted2, *_ = a._sync_to_disk_blocking()
    # Same version but file was gone → treated as modified + re-fetched.
    assert modified2 and os.path.exists(modified2[0])


def test_resolve_target_native_export_toggle(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    doc = {
        "id": "d", "name": "My Doc",
        "mimeType": "application/vnd.google-apps.document",
    }

    on = _make_adapter(mod, export_native=True, is_processable=lambda p: True)
    assert on._resolve_target(doc) == ("My Doc.txt", "text/plain")

    off = _make_adapter(mod, export_native=False, is_processable=lambda p: True)
    assert off._resolve_target(doc) is None


def test_resolve_target_sheet_and_unsupported(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod, export_native=True, is_processable=lambda p: True)
    sheet = {
        "id": "s", "name": "Budget",
        "mimeType": "application/vnd.google-apps.spreadsheet",
    }
    assert a._resolve_target(sheet) == ("Budget.csv", "text/csv")
    form = {
        "id": "f", "name": "Survey",
        "mimeType": "application/vnd.google-apps.form",
    }
    assert a._resolve_target(form) is None


def test_resolve_target_respects_is_processable(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(
        mod, export_native=True, is_processable=lambda p: p.endswith(".pdf")
    )
    pdf = {"id": "p", "name": "paper.pdf", "mimeType": "application/pdf"}
    txt = {"id": "t", "name": "notes.exe", "mimeType": "application/octet-stream"}
    assert a._resolve_target(pdf) == ("paper.pdf", None)
    assert a._resolve_target(txt) is None


def test_link_for_maps_path_to_view_url(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    _mock_drive(a, [_entry("abc", "one.pdf", "v1")])
    new, *_ = a._sync_to_disk_blocking()
    assert a.link_for(new[0]) == "https://drive.google.com/file/d/abc/view"


def test_ensure_ready_full_download_then_token(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    _mock_drive(a, [_entry("a", "one.pdf", "v1")])
    path = asyncio.run(a.ensure_ready())
    assert os.path.isdir(path)
    assert os.path.exists(a._manifest_path)
    token = asyncio.run(a.current_sync_token())
    assert token


class _FakeResp:
    def __init__(self, status_code, *, url="https://drive/x"):
        self.status_code = status_code
        self.url = url
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise _FakeHTTPError(f"{self.status_code} error", response=self)

    def close(self):
        self.closed = True


class _FakeRequestException(Exception):
    pass


class _FakeHTTPError(_FakeRequestException):
    def __init__(self, msg, *, response=None):
        super().__init__(msg)
        self.response = response


def _install_fake_requests(monkeypatch, mod, responses):
    """Make `import requests` inside the adapter return a stub whose
    get() yields the given sequence of _FakeResp / Exception, and stop
    backoff from actually sleeping."""
    import time as _t

    calls = {"n": 0}
    seq = list(responses)

    def _get(*args, **kwargs):
        r = seq[calls["n"]]
        calls["n"] += 1
        if isinstance(r, Exception):
            raise r
        return r

    fake = types.ModuleType("requests")
    fake.get = _get
    fake.RequestException = _FakeRequestException
    fake.HTTPError = _FakeHTTPError
    monkeypatch.setitem(sys.modules, "requests", fake)
    monkeypatch.setattr(_t, "sleep", lambda *_a, **_k: None)
    return calls


def test_drive_get_retries_transient_5xx(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"
    ok = _FakeResp(200)
    calls = _install_fake_requests(
        monkeypatch, mod, [_FakeResp(500), _FakeResp(503), ok]
    )
    resp = a._drive_get_with_retry("u", params={})
    assert resp is ok
    assert calls["n"] == 3  # two retries then success


def test_drive_get_raises_after_exhausting_retries(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"
    # More 500s than the retry budget allows.
    _install_fake_requests(monkeypatch, mod, [_FakeResp(500)] * 10)
    with pytest.raises(_FakeHTTPError):
        a._drive_get_with_retry("u", params={})


def test_drive_get_does_not_retry_non_retryable_4xx(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"
    calls = _install_fake_requests(
        monkeypatch, mod, [_FakeResp(404), _FakeResp(200)]
    )
    with pytest.raises(_FakeHTTPError):
        a._drive_get_with_retry("u", params={})
    assert calls["n"] == 1  # 404 surfaced immediately, no retry


def test_drive_get_retries_connection_errors(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"
    ok = _FakeResp(200)
    calls = _install_fake_requests(
        monkeypatch, mod, [_FakeRequestException("reset"), ok]
    )
    resp = a._drive_get_with_retry("u", params={})
    assert resp is ok
    assert calls["n"] == 2


def test_drive_get_remints_token_on_401_then_succeeds(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    forces: list[bool] = []
    a._valid_access_token = lambda *args, force=False: (
        forces.append(force) or "tok"
    )
    ok = _FakeResp(200)
    calls = _install_fake_requests(monkeypatch, mod, [_FakeResp(401), ok])
    resp = a._drive_get_with_retry("u", params={})
    assert resp is ok
    assert calls["n"] == 2  # 401, then a forced-token retry that succeeds
    assert forces == [False, True]  # second attempt forced a re-mint


def test_drive_get_persistent_401_fails_fast(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"
    # Plenty of 401s available, but we should only re-mint once.
    calls = _install_fake_requests(monkeypatch, mod, [_FakeResp(401)] * 5)
    with pytest.raises(_FakeHTTPError):
        a._drive_get_with_retry("u", params={})
    # First 401 → one forced re-mint retry; the second 401 is treated as a
    # non-retryable 4xx and surfaces immediately. No backoff loop.
    assert calls["n"] == 2


def test_sync_logs_progress_summary(tmp_path, monkeypatch):
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    msgs: list[str] = []
    monkeypatch.setattr(
        mod,
        "logger",
        types.SimpleNamespace(
            info=lambda m, *a, **k: msgs.append(m),
            warning=lambda m, *a, **k: None,
        ),
    )
    _mock_drive(a, [_entry("a", "one.pdf", "v1"), _entry("b", "two.pdf", "v1")])
    a._sync_to_disk_blocking()
    assert any("sync complete" in m and "2 new" in m for m in msgs)


# ---------------------------------------------------------------------------
# Per-file byte cap (listing + download)
# ---------------------------------------------------------------------------


class _ListResp:
    def __init__(self, files):
        self._files = files

    def json(self):
        return {"files": self._files}


def test_listing_leaves_out_files_over_the_byte_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("GDRIVE_MAX_FILE_BYTES", "1000")
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    assert a.max_file_bytes == 1000
    seen_params = []

    def _get(url, params=None, **kw):
        seen_params.append(params)
        return _ListResp([
            {"id": "small", "name": "small.pdf", "mimeType": "application/pdf", "modifiedTime": "t1", "size": "999"},
            {"id": "big", "name": "big.pdf", "mimeType": "application/pdf", "modifiedTime": "t2", "size": "1001"},
            {"id": "nosize", "name": "notes.txt", "mimeType": "text/plain", "modifiedTime": "t3"},
        ])

    a._drive_get_with_retry = _get
    entries = a._list_folder_blocking()
    assert [e["id"] for e in entries] == ["small", "nosize"]
    # ``size`` is requested so the skip happens before any download.
    assert "size" in seen_params[0]["fields"]


def test_default_cap_is_the_processing_read_cap(tmp_path, monkeypatch):
    monkeypatch.delenv("GDRIVE_MAX_FILE_BYTES", raising=False)
    mod = _load_adapter(monkeypatch, str(tmp_path))
    assert _make_adapter(mod).max_file_bytes == 256 * 1024 * 1024


def test_a_download_that_passes_the_cap_is_abandoned_and_left_out(tmp_path, monkeypatch):
    monkeypatch.setenv("GDRIVE_MAX_FILE_BYTES", "10")
    mod = _load_adapter(monkeypatch, str(tmp_path))
    a = _make_adapter(mod)
    a._valid_access_token = lambda *args, **kw: "tok"

    class _Stream:
        def __init__(self, body):
            self._body = body

        def iter_content(self, chunk_size=None):
            for i in range(0, len(self._body), 4):
                yield self._body[i:i + 4]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    bodies = {"ok": b"tiny", "export": b"x" * 40}
    a._drive_get_with_retry = lambda url, params=None, stream=False, **kw: _Stream(bodies["export" if "export" in url else "ok"])
    a._list_folder_blocking = lambda: [
        _entry("ok", "ok.pdf", "v1"),
        _entry("export", "doc.txt", "v2", export_mime="text/plain"),
    ]
    new, modified, deleted, token, old_hash, all_current = a._sync_to_disk_blocking()
    assert [os.path.basename(p) for p in new] == ["ok.pdf"]
    assert all_current == [os.path.join(a.work_tree, "ok", "ok.pdf")]
    assert not os.path.exists(os.path.join(a.work_tree, "export", "doc.txt"))
    assert not os.path.exists(os.path.join(a.work_tree, "export", "doc.txt.tmp"))

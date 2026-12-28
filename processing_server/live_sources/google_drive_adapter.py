"""Google Drive source adapter (per-user OAuth) for the
LiveSourceAdapter interface declared in `shared.live_sources`.

Pull-mode, materialises-on-disk: each sync lists the configured Drive
folder (recursively), downloads new/modified files into a per-dataset
working tree, and emits added / modified / deleted paths just like the
git adapter — so the existing live-folder ingestion path handles it
unchanged.

Auth is per-user OAuth: the upload modal runs a Google consent flow
(scope drive.readonly, offline access) and the resulting refresh token
is stored encrypted in `dataset.auth_secret_ciphertext`. This adapter
mints short-lived access tokens from that refresh token on each sync
using the deployment's OAuth client credentials
(GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET).

Drive's REST API is called directly (requests) to avoid pulling in
google-api-python-client; token refresh uses google-auth, which is
already a processing-server dependency.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
from typing import Optional

from shared.live_sources import (
    LiveSourceChangeSet,
    extract_drive_folder_id,
    gdrive_file_view_url,
    working_tree_path,
)
from shared.utils.logging import get_logger

logger = get_logger()

DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
_DRIVE_API = "https://www.googleapis.com/drive/v3/files"
_FOLDER_MIME = "application/vnd.google-apps.folder"

# Native Google formats → (export MIME, file extension). Anything not
# listed (forms, drawings, sites, …) is skipped — there's no sensible
# text export.
_GOOGLE_EXPORT: dict[str, tuple[str, str]] = {
    "application/vnd.google-apps.document": ("text/plain", ".txt"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
    "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
}

_MANIFEST_NAME = ".gdrive_manifest.json"
_HTTP_TIMEOUT = 120  # seconds, per Drive request
_LOG_EVERY = 25  # emit a download-progress line every N files

# Drive's REST API intermittently returns transient 5xx / 429 responses
# (and connections occasionally drop). Google's API guidelines explicitly
# recommend retrying these with exponential backoff. Without it, a single
# blip mid-listing fails the entire dataset sync. Tunable via env so a
# deployment can dial it up/down without a code change.
_DRIVE_MAX_RETRIES = int(os.environ.get("GDRIVE_MAX_RETRIES", "4"))
_DRIVE_RETRY_DELAY = float(os.environ.get("GDRIVE_RETRY_DELAY", "2.0"))
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

# Google OAuth access tokens live ≈1h. A full sync of a large Drive
# folder can easily run longer than that, so we refresh the cached token
# once it comes within this many seconds of expiry rather than waiting
# for the inevitable mid-download 401. Tunable via env.
_TOKEN_REFRESH_BUFFER_SECONDS = int(
    os.environ.get("GDRIVE_TOKEN_REFRESH_BUFFER", "300")
)


def _oauth_client() -> tuple[str, str]:
    """Return (client_id, client_secret) from env, or raise a clear error."""
    cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    if not cid or not secret:
        raise RuntimeError(
            "Google Drive sources require GOOGLE_OAUTH_CLIENT_ID and "
            "GOOGLE_OAUTH_CLIENT_SECRET to be set on the processing "
            "server. See the Google Drive live-source setup notes."
        )
    return cid, secret


class _FileTooLarge(Exception):
    """A Drive download that passed the per-file byte cap mid-stream."""


def _max_file_bytes() -> int:
    """Per-file byte cap for a Drive sync: ``GDRIVE_MAX_FILE_BYTES``, else
    the processing server's own read cap (``MAX_FILE_BYTES_FOR_PROCESSING``,
    256 MB — a larger file is never read anyway, so nothing that reached
    the map before is lost). A listed file whose ``size`` is above it is
    left out of the sync; a download that passes it (an export has no
    size up front) is abandoned. Before this a Drive folder could pull an
    unbounded file onto the worker's disk."""
    raw = os.environ.get("GDRIVE_MAX_FILE_BYTES", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    try:
        from utils.file_io import MAX_FILE_BYTES_FOR_PROCESSING

        return int(MAX_FILE_BYTES_FOR_PROCESSING)
    except Exception:  # loaded outside the processing server (tests)
        return 256 * 1024 * 1024


def _sanitize_filename(name: str) -> str:
    """Make a Drive file name safe to use as a single path segment."""
    name = (name or "untitled").strip().replace("/", "_").replace("\\", "_")
    name = re.sub(r"[\x00-\x1f]", "", name)
    return name[:200] or "untitled"


class GDriveSourceAdapter:
    source_type = "gdrive"

    def __init__(
        self,
        dataset_id: int,
        source_url: str,
        refresh_token: Optional[str],
        *,
        export_native: bool = False,
        is_processable: Optional[callable] = None,
    ) -> None:
        self.dataset_id = dataset_id
        self.source_url = source_url
        self.refresh_token = refresh_token
        self.export_native = export_native
        self.is_processable = is_processable
        self.max_file_bytes = _max_file_bytes()
        # Lazily-built, self-refreshing google-auth Credentials. Held for
        # the adapter's lifetime so a long sync refreshes one token rather
        # than minting a fresh one that then ages out mid-download.
        self._creds = None
        folder_id = extract_drive_folder_id(source_url)
        if not folder_id:
            raise ValueError(
                f"Could not extract a Google Drive folder id from "
                f"source_url {source_url!r}"
            )
        self.folder_id = folder_id

    # ---- Registry hook ------------------------------------------------

    @classmethod
    def from_dataset(cls, dataset, **overrides) -> "GDriveSourceAdapter":
        import os as _os

        from utils.data import is_supported_extension
        from shared.auth.crypto import decrypt as crypto_decrypt

        ciphertext = overrides.get(
            "auth_secret_ciphertext", dataset.auth_secret_ciphertext
        )
        refresh_token = crypto_decrypt(ciphertext) if ciphertext else None

        settings = dataset.settings or {}
        export_native = bool(settings.get("gdrive_export_native"))

        # Compose the deployment allowlist with the per-dataset
        # exclude_extensions list, identical to the git adapter (ADR-059).
        excluded = set(settings.get("exclude_extensions") or [])
        if excluded:
            def _is_processable(path: str, _excluded=excluded) -> bool:
                if not is_supported_extension(path):
                    return False
                ext = _os.path.splitext(path)[1].lower()
                return ext not in _excluded
            composed = _is_processable
        else:
            composed = is_supported_extension

        return cls(
            dataset_id=dataset.id,
            source_url=overrides.get("source_url", dataset.source_url),
            refresh_token=overrides.get("refresh_token", refresh_token),
            export_native=overrides.get("export_native", export_native),
            is_processable=overrides.get("is_processable", composed),
        )

    # ---- Paths --------------------------------------------------------

    @property
    def work_tree(self) -> str:
        return working_tree_path(self.dataset_id)

    @property
    def _manifest_path(self) -> str:
        return os.path.join(self.work_tree, _MANIFEST_NAME)

    # ---- LiveSourceAdapter --------------------------------------------

    async def ensure_ready(self) -> str:
        """Create the work tree and, on first setup, do a full download.

        Mirrors the git adapter's clone: if we've never materialised
        this folder (no manifest), pull everything now so the initial
        os.walk-based ingest sees real files. Returns the work-tree path.
        """
        os.makedirs(self.work_tree, exist_ok=True)
        if not os.path.exists(self._manifest_path):
            await asyncio.to_thread(self._sync_to_disk_blocking)
        return self.work_tree

    async def fetch_changes(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        new, modified, deleted, token, _old_hash, _all = await asyncio.to_thread(
            self._sync_to_disk_blocking
        )
        return LiveSourceChangeSet(
            new_files=new,
            modified_files=modified,
            deleted_files=deleted,
            sync_token=token,
        )

    async def fetch_changes_v2(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        """v2-engine fetch: the on-disk manifest diff, PLUS token-mismatch
        recovery.

        The manifest diff is computed against the manifest on disk, not the
        caller's token — so a crash after the manifest advanced but before
        the DB committed silently loses that delta on retry (the legacy
        at-most-once gap). And on the FIRST sync, ``ensure_ready`` has
        already downloaded everything and written the manifest, so the diff
        comes back empty and a v2 dataset would ingest nothing. Both cases
        are detected the same way (the caller's token doesn't match the
        pre-diff manifest) and healed the same way: emit the ENTIRE current
        tree as a full-state change set — snapshot reconciliation with
        content hashes makes re-delivery of already-ingested files a no-op."""
        new, modified, deleted, token, old_hash, all_current = (
            await asyncio.to_thread(self._sync_to_disk_blocking)
        )
        if last_sync_token is not None and last_sync_token == old_hash:
            return LiveSourceChangeSet(
                new_files=new,
                modified_files=modified,
                deleted_files=deleted,
                sync_token=token,
            )
        logger.info(
            f"gdrive[{self.dataset_id}]: token mismatch or first sync "
            f"(token={last_sync_token!r}) — emitting full state "
            f"({len(all_current)} file(s))"
        )
        return LiveSourceChangeSet(
            new_files=all_current,
            sync_token=token,
            full_state=True,
        )

    async def current_sync_token(self) -> Optional[str]:
        """List-only manifest hash (no download)."""
        try:
            entries = await asyncio.to_thread(self._list_folder_blocking)
        except Exception as e:
            logger.warning(
                f"gdrive[{self.dataset_id}]: current_sync_token failed: {e}"
            )
            return None
        return self._manifest_hash(entries)

    def link_for(self, item_id: str) -> Optional[str]:
        """Map a local work-tree path back to its Drive view URL.

        `item_id` is an absolute path inside the work tree as emitted by
        fetch_changes. We resolve it via the manifest's path→id index.
        """
        manifest = self._read_manifest()
        try:
            rel = os.path.relpath(item_id, self.work_tree)
        except ValueError:
            return None
        for file_id, rec in manifest.items():
            if rec.get("path") == rel:
                return gdrive_file_view_url(file_id)
        return None

    def cleanup(self) -> None:
        if os.path.isdir(self.work_tree):
            shutil.rmtree(self.work_tree, ignore_errors=True)
            logger.info(f"gdrive[{self.dataset_id}]: removed working tree")

    # ---- Manifest helpers ---------------------------------------------

    def _read_manifest(self) -> dict:
        try:
            with open(self._manifest_path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write_manifest(self, manifest: dict) -> None:
        tmp = self._manifest_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(manifest, f, separators=(",", ":"))
        os.replace(tmp, self._manifest_path)

    @staticmethod
    def _manifest_hash(entries: list[dict]) -> str:
        """Stable token over (id, version) of every processable entry."""
        parts = sorted(f"{e['id']}:{e['version']}" for e in entries)
        return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()

    # ---- Drive REST (blocking; run via asyncio.to_thread) -------------

    def _valid_access_token(self, *, force: bool = False) -> str:
        """Return a non-expired Drive access token, refreshing as needed.

        A full sync of a large folder can run for well over an hour —
        longer than a Google OAuth access token lives (≈1h). Minting one
        token up front and reusing it for every download therefore
        guarantees a mid-sync 401 on big datasets (the failure mode this
        method exists to prevent). Instead we hold the google-auth
        Credentials object and refresh it lazily: whenever the cached
        token is missing, already expired, or within
        _TOKEN_REFRESH_BUFFER_SECONDS of expiry — or `force` is set, e.g.
        after a 401 — we refresh from the stored refresh token. The
        buffer keeps a long download loop from ever handing a request a
        token that dies in flight.
        """
        if not self.refresh_token:
            raise RuntimeError(
                f"gdrive[{self.dataset_id}]: no refresh token stored; "
                "reconnect the Google account for this dataset."
            )
        import datetime

        from google.auth.transport.requests import Request as GoogleRequest
        from google.oauth2.credentials import Credentials

        creds = self._creds
        if creds is None:
            client_id, client_secret = _oauth_client()
            creds = Credentials(
                token=None,
                refresh_token=self.refresh_token,
                client_id=client_id,
                client_secret=client_secret,
                token_uri=GOOGLE_TOKEN_URI,
                scopes=DRIVE_SCOPES,
            )
            self._creds = creds

        needs_refresh = force or not creds.token or creds.expiry is None
        if not needs_refresh:
            # google-auth stores `expiry` as a naive UTC datetime.
            remaining = (
                creds.expiry - datetime.datetime.utcnow()
            ).total_seconds()
            needs_refresh = remaining <= _TOKEN_REFRESH_BUFFER_SECONDS
        if needs_refresh:
            creds.refresh(GoogleRequest())
        return creds.token

    def _resolve_target(self, item: dict) -> Optional[tuple[str, Optional[str]]]:
        """Map a Drive item to (filename, export_mime).

        Returns None when the item should be skipped (unsupported native
        type, native type with export disabled, or a filename the
        is_processable predicate rejects). export_mime is None for
        regular binary downloads.
        """
        mime = item.get("mimeType", "")
        name = item.get("name", "untitled")
        if mime in _GOOGLE_EXPORT:
            if not self.export_native:
                return None
            export_mime, ext = _GOOGLE_EXPORT[mime]
            filename = _sanitize_filename(name) + ext
            export = export_mime
        elif mime.startswith("application/vnd.google-apps."):
            # Folders are handled by the recursive walk; other native
            # types (forms, drawings, …) have no text export.
            return None
        else:
            filename = _sanitize_filename(name)
            export = None
        if self.is_processable and not self.is_processable(filename):
            return None
        return filename, export

    def _drive_get_with_retry(
        self, url: str, *, params: dict, stream: bool = False
    ):
        """GET a Drive URL with a freshly-validated access token, retrying
        transient 5xx/429 and connection errors with exponential backoff.

        The Authorization header is rebuilt from `_valid_access_token()`
        on every attempt, so a long-running download loop never reuses a
        token past its expiry. A 401 (expired/revoked access token)
        triggers a single forced re-mint from the refresh token and an
        immediate retry; if it persists, the grant is genuinely bad and
        we surface it rather than looping.

        Returns a Response with a 2xx status (caller still owns it — for
        streaming downloads use it as a context manager). On a non-retryable
        4xx, raises immediately via raise_for_status(). On exhausted retries,
        re-raises the last error so the failure still surfaces.
        """
        import time

        import requests

        last_exc: Optional[Exception] = None
        remint_used = False
        force_token = False
        for attempt in range(_DRIVE_MAX_RETRIES + 1):
            headers = {
                "Authorization": (
                    f"Bearer {self._valid_access_token(force=force_token)}"
                )
            }
            force_token = False
            try:
                resp = requests.get(
                    url, headers=headers, params=params,
                    stream=stream, timeout=_HTTP_TIMEOUT,
                )
            except requests.RequestException as e:
                # Connection reset / timeout / DNS blip — retryable.
                last_exc = e
            else:
                if resp.status_code == 401 and not remint_used:
                    # Access token expired or was rejected mid-sync. Force
                    # a one-time re-mint from the refresh token and retry
                    # immediately (no backoff); we only do this once so a
                    # genuinely revoked grant still fails fast.
                    remint_used = True
                    force_token = True
                    last_exc = requests.HTTPError(
                        f"401 Unauthorized for url: {resp.url}", response=resp,
                    )
                    resp.close()
                    logger.warning(
                        f"gdrive[{self.dataset_id}]: Drive returned 401; "
                        "re-minting access token and retrying…"
                    )
                    continue
                if resp.status_code not in _RETRY_STATUS:
                    # 2xx returns the response; non-retryable 4xx raises here.
                    resp.raise_for_status()
                    return resp
                last_exc = requests.HTTPError(
                    f"{resp.status_code} Server Error for url: {resp.url}",
                    response=resp,
                )
                resp.close()  # release the connection before retrying

            if attempt < _DRIVE_MAX_RETRIES:
                delay = _DRIVE_RETRY_DELAY * (2 ** attempt)
                logger.warning(
                    f"gdrive[{self.dataset_id}]: transient Drive error "
                    f"(attempt {attempt + 1}/{_DRIVE_MAX_RETRIES + 1}): "
                    f"{last_exc}. Retrying in {delay:.1f}s…"
                )
                time.sleep(delay)

        logger.error(
            f"gdrive[{self.dataset_id}]: Drive request failed after "
            f"{_DRIVE_MAX_RETRIES + 1} attempts: {last_exc}"
        )
        raise last_exc

    def _list_folder_blocking(self) -> list[dict]:
        """Recursively list processable files under the folder.

        Each entry: {id, name, mimeType, version, filename, export_mime}.
        `version` is md5Checksum when present, else modifiedTime.
        """
        out: list[dict] = []
        logger.info(
            f"gdrive[{self.dataset_id}]: listing Drive folder "
            f"{self.folder_id} (recursive)…"
        )
        # BFS over folders so we don't recurse unbounded in Python.
        pending = [self.folder_id]
        seen_folders: set[str] = set()
        oversized = 0
        while pending:
            folder = pending.pop()
            if folder in seen_folders:
                continue
            seen_folders.add(folder)
            page_token = None
            while True:
                params = {
                    "q": f"'{folder}' in parents and trashed=false",
                    "fields": (
                        "nextPageToken,"
                        "files(id,name,mimeType,modifiedTime,md5Checksum,size)"
                    ),
                    "pageSize": 1000,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                }
                if page_token:
                    params["pageToken"] = page_token
                resp = self._drive_get_with_retry(
                    _DRIVE_API, params=params,
                )
                body = resp.json()
                for item in body.get("files", []):
                    mime = item.get("mimeType", "")
                    if mime == _FOLDER_MIME:
                        pending.append(item["id"])
                        continue
                    target = self._resolve_target(item)
                    if target is None:
                        continue
                    # Drive reports ``size`` for binary files (not for native
                    # Docs, which are exported); skip anything over the cap
                    # before a byte of it is downloaded.
                    size = item.get("size")
                    if size is not None and str(size).isdigit() and int(size) > self.max_file_bytes:
                        oversized += 1
                        continue
                    filename, export_mime = target
                    version = item.get("md5Checksum") or item.get(
                        "modifiedTime", ""
                    )
                    out.append({
                        "id": item["id"],
                        "name": item.get("name", "untitled"),
                        "mimeType": mime,
                        "version": version,
                        "filename": filename,
                        "export_mime": export_mime,
                    })
                page_token = body.get("nextPageToken")
                if not page_token:
                    break
        logger.info(
            f"gdrive[{self.dataset_id}]: listing complete — "
            f"{len(out)} processable file(s) across {len(seen_folders)} folder(s)"
            + (f"; {oversized} over {self.max_file_bytes} bytes left out" if oversized else "")
        )
        return out

    def _download_blocking(self, entry: dict, dest_abs: str) -> None:
        if entry["export_mime"]:
            url = f"{_DRIVE_API}/{entry['id']}/export"
            params = {"mimeType": entry["export_mime"]}
        else:
            url = f"{_DRIVE_API}/{entry['id']}"
            params = {"alt": "media", "supportsAllDrives": "true"}
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        with self._drive_get_with_retry(
            url, params=params, stream=True,
        ) as resp:
            tmp = dest_abs + ".tmp"
            written = 0
            try:
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=1 << 16):
                        if not chunk:
                            continue
                        written += len(chunk)
                        if written > self.max_file_bytes:
                            raise _FileTooLarge(
                                f"{entry.get('name') or entry['id']} exceeds "
                                f"{self.max_file_bytes} bytes"
                            )
                        f.write(chunk)
            except _FileTooLarge:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            os.replace(tmp, dest_abs)

    def _sync_to_disk_blocking(
        self,
    ) -> tuple[list[str], list[str], list[str], str, Optional[str], list[str]]:
        """List → diff against persisted manifest → download changed →
        delete removed → write new manifest. Returns
        (new_abs, modified_abs, deleted_abs, sync_token, old_manifest_hash,
        all_current_abs) — the last two feed fetch_changes_v2's
        token-mismatch recovery (old_manifest_hash is None on first sync)."""
        os.makedirs(self.work_tree, exist_ok=True)
        entries = self._list_folder_blocking()
        old = self._read_manifest()
        old_hash = (
            self._manifest_hash(
                [
                    {"id": fid, "version": rec.get("version")}
                    for fid, rec in old.items()
                ]
            )
            if old
            else None
        )

        new_manifest: dict = {}
        new_files: list[str] = []
        modified_files: list[str] = []
        renamed_away: list[str] = []
        downloaded = 0
        bytes_total = 0

        for e in entries:
            fid = e["id"]
            rel = os.path.join(fid, e["filename"])
            dest_abs = os.path.join(self.work_tree, rel)
            prev = old.get(fid)
            changed = prev is None or prev.get("version") != e["version"]
            # Re-download if the local file vanished even when unchanged.
            if not changed and not os.path.exists(dest_abs):
                changed = True
            if changed:
                try:
                    self._download_blocking(e, dest_abs)
                except _FileTooLarge as exc:
                    # Left out of the manifest: a previous version on disk is
                    # removed with the other deletions below.
                    logger.warning(f"gdrive[{self.dataset_id}]: {exc}; left out of the sync")
                    continue
                downloaded += 1
                try:
                    bytes_total += os.path.getsize(dest_abs)
                except OSError:
                    pass
                if downloaded % _LOG_EVERY == 0:
                    logger.info(
                        f"gdrive[{self.dataset_id}]: downloaded {downloaded} "
                        f"file(s) so far ({bytes_total / 1e6:.1f} MB)…"
                    )
                if prev is None:
                    new_files.append(dest_abs)
                else:
                    # The stored path may differ if the file was renamed;
                    # treat the new path as modified, clean the old file,
                    # AND report the old path as deleted — consumers key
                    # items by path, so without the deletion the renamed
                    # file's previous identity would ghost forever.
                    old_rel = prev.get("path")
                    if old_rel and old_rel != rel:
                        old_abs = os.path.join(self.work_tree, old_rel)
                        if os.path.exists(old_abs):
                            os.remove(old_abs)
                        renamed_away.append(old_abs)
                    modified_files.append(dest_abs)
            new_manifest[fid] = {
                "path": rel,
                "version": e["version"],
                "name": e["name"],
            }

        # Deletions: ids present in the old manifest but gone now, plus the
        # old paths of renamed files.
        deleted_files: list[str] = list(renamed_away)
        for fid, rec in old.items():
            if fid not in new_manifest:
                rel = rec.get("path")
                if not rel:
                    continue
                abs_path = os.path.join(self.work_tree, rel)
                deleted_files.append(abs_path)
                if os.path.exists(abs_path):
                    os.remove(abs_path)

        self._write_manifest(new_manifest)
        logger.info(
            f"gdrive[{self.dataset_id}]: sync complete — {len(new_files)} new, "
            f"{len(modified_files)} modified, {len(deleted_files)} deleted "
            f"({bytes_total / 1e6:.1f} MB downloaded)"
        )
        all_current = [
            os.path.join(self.work_tree, rec["path"])
            for rec in new_manifest.values()
        ]
        return (
            new_files,
            modified_files,
            deleted_files,
            self._manifest_hash(entries),
            old_hash,
            all_current,
        )

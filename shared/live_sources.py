"""Live source registry — extensible URL-sourced dataset adapters (ADR-052).

A `LiveSourceAdapter` is a polymorphic stand-in for "where the files of
a live folder dataset come from when the source isn't a local
filesystem." Today's only concrete adapter is `git`, but the same
interface fits other shapes:

  * `git`        — clone a repo, diff between SHAs (current MVP)
  * `http_json`  — periodically GET a JSON endpoint, treat each entry as
                   an object, diff against last fetch's content hash
  * `atom_feed`  — RSS/Atom feed, items are entries
  * `s3_prefix`  — list S3 objects, treat as files

This module declares the interface and a small registry. Concrete
adapters live alongside the code that owns their dependencies:

  * `git`        — `processing_server/live_sources/git_adapter.py`
                   (depends on the `git` CLI being available)

Both servers (`app_server` and `processing_server`) import this module
to look up adapter metadata (capabilities, secret resolution, link
construction). Heavy clone/fetch logic stays in the processing-server-
specific adapter file.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol


# ---------------------------------------------------------------------------
# Data shapes shared by all adapters
# ---------------------------------------------------------------------------


@dataclass
class LiveSourceChangeSet:
    """Diff result between two sync points.

    `new_files` / `modified_files` / `deleted_files` are lists of
    *adapter-defined identifiers* — for filesystem-backed adapters these
    are absolute paths; for adapters that don't materialise content on
    disk (e.g. http_json), they may be opaque keys the adapter knows how
    to resolve to content. The processing pipeline treats them as
    opaque file references when calling `materialise_item`.

    `renamed_files` is a list of `(old_id, new_id)` pairs.

    `sync_token` is the new "where we are now" marker the adapter
    should be queried with on the next tick (a commit SHA for git, a
    content hash or last-modified timestamp for http endpoints).
    """

    new_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    renamed_files: list[tuple[str, str]] = field(default_factory=list)
    sync_token: Optional[str] = None
    # True when new_files is the source's ENTIRE current state (initial sync
    # or lost/unknown sync token) rather than a delta. Snapshot-capable
    # consumers (v2 engine) reconcile: anything they hold that's absent gets
    # retracted. Legacy consumers ignore it.
    full_state: bool = False
    # Changed identifiers rejected by the adapter's own filters (size cap,
    # extension exclusion). They may have been ingested while they still
    # passed — consumers retract them so stale content never keeps serving.
    # Deliberately NOT part of is_empty(): legacy staging ignores these.
    filtered_files: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.new_files
            or self.modified_files
            or self.deleted_files
            or self.renamed_files
        )

    def as_watcher_changes(self) -> dict:
        return {
            "new_files": list(self.new_files),
            "modified_files": list(self.modified_files),
            "deleted_files": list(self.deleted_files),
            "renamed_files": list(self.renamed_files),
        }


@dataclass
class LiveSourceItem:
    """The canonical shape every adapter resolves an item id into.

    See ADR-053. Adapters that materialise files on disk (git) build
    this from the working tree on demand; push adapters read
    it from their persisted batch cache.
    """

    id: str                            # stable identity within the dataset
    title: str
    text: str
    link: Optional[str] = None
    image: Optional[str] = None
    embedding: Optional[list[float]] = None  # None ⇒ pipeline embeds
    metadata: dict = field(default_factory=dict)
    deleted: bool = False              # True ⇒ retract from the map


# ---------------------------------------------------------------------------
# Adapter interface
# ---------------------------------------------------------------------------


class LiveSourceAdapter(Protocol):
    """Interface every URL-sourced live folder adapter implements.

    Methods are async because most adapters do network I/O. Adapters
    are constructed with the dataset they're bound to, plus any
    config; they hold their own per-dataset state (working trees,
    caches) keyed by `dataset.id`.
    """

    source_type: str  # "git", "http_json", ...
    dataset_id: int

    async def ensure_ready(self) -> str:
        """Idempotently set up local state needed to ingest.

        For git that's `clone`. For http_json that may be a no-op.
        Returns a string identifier of the local resource (work tree
        path / cache path) that the pipeline can read from. This value
        also gets stored on `dataset.folder_path` so the existing
        live-folder ingestion code path Just Works.
        """
        ...

    async def fetch_changes(self, last_sync_token: Optional[str]) -> LiveSourceChangeSet:
        """Diff against the previously persisted sync token.

        If `last_sync_token` is None (first sync) the adapter should
        emit every currently-visible item as `new_files`.
        """
        ...

    async def current_sync_token(self) -> Optional[str]:
        """Cheap query for the adapter's current sync token.

        Used after initial ingestion to seed `last_synced_sha` so the
        watcher's first tick doesn't re-emit every item. For git this
        is `git rev-parse HEAD`; for http_json it might be a hash of
        the last fetched body. Adapters may return None if they don't
        have a stable token.
        """
        ...

    def link_for(self, item_id: str) -> Optional[str]:
        """Build the public-facing `link` URL stored on Object rows.

        Returns None to fall back to a generic `file://...` derived
        from the item id.
        """
        ...

    async def materialize_items(self, item_ids: list[str]) -> list["LiveSourceItem"]:
        """Resolve item ids to full LiveSourceItem records.

        Filesystem-backed adapters (git) read content from the work
        tree on demand. Push adapters read from their
        persisted batch cache. Default (in subclasses that
        materialise on disk) reads files via standard ingestion.
        """
        ...

    def accepts_push(self) -> bool:
        """True if this adapter consumes pushed batches via
        `ingest_batch`. False for poll-only adapters like git."""
        return False

    async def ingest_batch(self, payload: dict) -> str:
        """Persist a pushed batch and return its batch_id.

        Push-mode adapters override this; poll-only adapters raise
        NotImplementedError.
        """
        raise NotImplementedError(
            f"{self.source_type!r} adapter does not accept pushed batches"
        )

    def cleanup(self) -> None:
        """Remove any local state for this dataset (work trees, caches)."""
        ...


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass
class LiveSourceSpec:
    """Static metadata about an adapter type.

    Held by the registry so callers (UI, app_server) can introspect what
    source types exist without importing heavy adapter modules.
    """

    source_type: str
    label: str
    description: str
    # Lazy import path: "module:ClassName". Resolved on first
    # `build_adapter` call so adapters with optional dependencies
    # don't break startup if those deps are missing.
    impl: str
    # Default sync interval in seconds.
    default_sync_interval_seconds: int = 300
    # If True, the app server should generate a webhook secret at
    # dataset creation time (and surface it to the user).
    supports_webhooks: bool = False
    # If True, the adapter pre-clones / pre-downloads on the first
    # `ensure_ready()` call (so the existing pending-flow ingestion
    # works without changes).
    materialises_on_disk: bool = True
    # If True, every emitted item already has `.embedding` set; the
    # pipeline's step 5 (embedding generation) short-circuits. The
    # dataset must record the embedding model + dimensions so future
    # batches can be validated against it (see ADR-053).
    provides_embeddings: bool = False
    # If True, dataset creation requires a Tenant (the source is
    # multi-tenant by construction; the UI hides it from non-tenant
    # flows). Today applies to `push`; other adapters are False.
    is_multi_tenant: bool = False
    # If True, the adapter accepts pushed batches via `ingest_batch()`.
    # Push-mode sources expose ingest endpoints on the app server;
    # poll-mode sources rely on `fetch_changes()` ticks alone.
    accepts_push: bool = False
    # Free-form per-spec metadata (documentation links, etc).
    extra: dict = field(default_factory=dict)


_REGISTRY: dict[str, LiveSourceSpec] = {}


def register_source(spec: LiveSourceSpec) -> None:
    """Add (or override) an adapter spec keyed by `spec.source_type`."""
    _REGISTRY[spec.source_type] = spec


def get_source_spec(source_type: str) -> Optional[LiveSourceSpec]:
    return _REGISTRY.get(source_type)


def all_source_specs() -> list[LiveSourceSpec]:
    return list(_REGISTRY.values())


def build_adapter(dataset, **overrides) -> LiveSourceAdapter:
    """Resolve `dataset.source_type` to a concrete adapter instance.

    Imports the adapter implementation lazily. Raises ValueError if the
    source type isn't registered or the impl path is invalid.
    """
    spec = _REGISTRY.get(dataset.source_type)
    if spec is None:
        raise ValueError(f"Unknown live source type: {dataset.source_type!r}")
    module_name, _, class_name = spec.impl.partition(":")
    if not module_name or not class_name:
        raise ValueError(
            f"Adapter spec for {spec.source_type!r} has invalid impl {spec.impl!r}"
        )
    import importlib
    mod = importlib.import_module(module_name)
    cls = getattr(mod, class_name)
    return cls.from_dataset(dataset, **overrides)


# ---------------------------------------------------------------------------
# Built-in adapter registrations
#
# We register specs (metadata only) here so both servers see the same
# catalog; the heavy implementations live in processing_server and are
# imported lazily via `build_adapter`.
# ---------------------------------------------------------------------------


register_source(
    LiveSourceSpec(
        source_type="git",
        label="Git repository",
        description=(
            "Clone a remote git repository and reflect added / modified / "
            "deleted / renamed files as the upstream branch advances. "
            "Provider-neutral (GitHub, GitLab, Bitbucket, self-hosted)."
        ),
        impl="live_sources.git_adapter:GitSourceAdapter",
        default_sync_interval_seconds=300,
        supports_webhooks=True,
        materialises_on_disk=True,
        provides_embeddings=False,
        is_multi_tenant=False,
        accepts_push=False,
    )
)


register_source(
    LiveSourceSpec(
        source_type="push",
        label="Partner push stream",
        description=(
            "Receive batches of pre-embedded items from a partner backend via "
            "signed HTTP push. Each partner user becomes an independent LatentLab "
            "user with their own private map. See ADR-053."
        ),
        impl="live_sources.push_adapter:PushSourceAdapter",
        default_sync_interval_seconds=60,  # how often to drain the pending/ queue
        supports_webhooks=False,           # uses dedicated /ingest endpoint instead
        materialises_on_disk=False,        # batches live in pending/ jsonl files
        provides_embeddings=True,
        is_multi_tenant=True,
        accepts_push=True,
    )
)

register_source(
    LiveSourceSpec(
        source_type="gdrive",
        label="Google Drive folder",
        description=(
            "Mirror a Google Drive folder (recursively) and reflect added / "
            "modified / removed files as objects. Per-user OAuth: connect "
            "your Google account on the upload form. Optionally exports "
            "native Google Docs / Sheets / Slides to text/csv."
        ),
        impl="live_sources.google_drive_adapter:GDriveSourceAdapter",
        default_sync_interval_seconds=300,
        supports_webhooks=False,
        materialises_on_disk=True,
        provides_embeddings=False,
        is_multi_tenant=False,
        accepts_push=False,
    )
)

register_source(
    LiveSourceSpec(
        source_type="folder",
        label="Server folder",
        description=(
            "Watch a directory on the server's filesystem (or a mounted "
            "volume) and reflect added / modified / deleted files. The "
            "folder is read-only to LatentLab; sync state lives outside "
            "it. Which paths may be watched is a deployment decision: "
            "LATENTLAB_LOCAL_FOLDER_ROOTS allowlists the permitted roots "
            "(unset ⇒ disabled)."
        ),
        impl="live_sources.folder_adapter:FolderSourceAdapter",
        default_sync_interval_seconds=60,
        supports_webhooks=False,
        materialises_on_disk=True,
        provides_embeddings=False,
        is_multi_tenant=False,
        accepts_push=False,
        # The source_url IS a local path — dataset creation validates it
        # against the allowlist and stores it as folder_path (no working
        # tree is materialised for this adapter).
        extra={"local_path_source": True},
    )
)

register_source(
    LiveSourceSpec(
        source_type="apple_mail",
        label="Apple Mail",
        description=(
            "Map the mail Apple Mail keeps on this Mac (~/Library/Mail): one "
            "item per message, tagged with the mailbox it is filed in, with "
            "sender, recipients, subject, thread and date as metadata. "
            "Read-only; attachments are not read. macOS only, and the app "
            "needs Full Disk Access to read the Mail store."
        ),
        impl="live_sources.apple_mail_adapter:AppleMailSourceAdapter",
        default_sync_interval_seconds=300,
        supports_webhooks=False,
        materialises_on_disk=True,
        provides_embeddings=False,
        is_multi_tenant=False,
        accepts_push=False,
        extra={
            # A local path, validated against the folder allowlist like the
            # `folder` source; defaults to the standard Mail store.
            "local_path_source": True,
            "default_source_url": "~/Library/Mail",
            # No legacy lane exists: the dataset is always a v2 dataset.
            "v2_only": True,
            # The door checks the store is present and readable first.
            "apple_mail": True,
        },
    )
)

# Future: register http_json, atom_feed, s3_prefix, …


# ---------------------------------------------------------------------------
# Storage layout for push-mode sources
# ---------------------------------------------------------------------------


def live_sources_root() -> str:
    """Root directory for push-source persisted state."""
    return os.environ.get("LIVE_SOURCES_PATH", "/var/lib/latentlab/sources")


def allowed_folder_roots() -> list:
    """Deployment allowlist for local-folder sources (the ``folder``
    adapter): colon-separated realpaths in LATENTLAB_LOCAL_FOLDER_ROOTS,
    falling back to DATASETS_PATH (the root the legacy live-folder picker
    already exposes). Empty ⇒ folder sources are disabled."""
    raw = os.environ.get("LATENTLAB_LOCAL_FOLDER_ROOTS", "")
    roots = [os.path.realpath(p) for p in raw.split(":") if p.strip()]
    if not roots:
        datasets_path = os.environ.get("DATASETS_PATH", "").strip()
        if datasets_path:
            roots = [os.path.realpath(datasets_path)]
    return roots


def v2_source_config(source_type: Optional[str]) -> dict:
    """The v2 ``source.config`` of a live-source dataset — ONE definition
    for the door that creates the row (app server) and the sync that may
    have to (processing server).

    ``field_map.group``: live-source items carry their grouping key in
    ``metadata["group"]`` (a file's MIME type, a push stream's subreddit /
    source); the serving layer's group column resolves through this map.
    Without it the map has nothing to colour by under "Group"."""
    return {"source_type": source_type, "field_map": {"group": "group"}}


# ---------------------------------------------------------------------------
# Apple Mail store (ADR-082)
# ---------------------------------------------------------------------------

APPLE_MAIL_ACCESS_HELP = (
    "This app is not allowed to read Apple Mail. Open System Settings → "
    "Privacy & Security → Full Disk Access, turn it on for this app, then "
    "quit and reopen the app."
)


def apple_mail_store(root: str) -> str:
    """The message store inside an Apple Mail directory: ``root`` itself
    when it is a ``V<n>`` directory, else its highest-numbered ``V<n>``
    child (``~/Library/Mail/V10``).

    Raises ``PermissionError`` when macOS refuses the listing (the app
    lacks Full Disk Access — callers say so with
    ``APPLE_MAIL_ACCESS_HELP``), ``FileNotFoundError`` when the directory
    or a ``V<n>`` store is absent (Apple Mail was never set up here)."""
    import re as _re

    version = _re.compile(r"^V(\d+)$")
    if not os.path.isdir(root):
        # isdir() is False for a protected directory too: ask for the
        # listing so a permission refusal surfaces as what it is.
        os.listdir(root)
        raise FileNotFoundError(f"No Apple Mail directory at {root}")
    if version.match(os.path.basename(os.path.normpath(root))):
        os.listdir(root)
        return root
    best = None
    for name in os.listdir(root):
        m = version.match(name)
        if m and os.path.isdir(os.path.join(root, name)):
            if best is None or int(m.group(1)) > best[0]:
                best = (int(m.group(1)), name)
    if best is None:
        raise FileNotFoundError(
            f"No Apple Mail message store (a V<n> directory) in {root}. "
            "Set up Apple Mail on this Mac first."
        )
    store = os.path.join(root, best[1])
    os.listdir(store)
    return store


#: Source adapters whose items are files on this server's disk (a watched
#: folder, a git / Drive working tree). Only THEIR items may carry
#: ``file://`` refs the workers open — a ref that arrived in a CSV cell or
#: a push payload must never read the worker's filesystem.
FILE_SOURCE_TYPES = ("folder", "git", "gdrive")


def local_source_file(ref: Optional[str]) -> tuple:
    """``(path, None)`` for a ``file://`` ref that resolves to an existing
    file inside a root a live source may occupy (the folder allowlist, the
    git / Drive working trees), else ``(None, reason)``. Defence in depth
    behind ``FILE_SOURCE_TYPES``: the sync writes these refs from
    adapter-walked paths, never from request bodies."""
    if not ref or not str(ref).startswith("file://"):
        return None, "not a local file reference"
    path = os.path.realpath(str(ref)[len("file://"):])
    for root in list(allowed_folder_roots()) + [repos_root()]:
        if not root:
            continue
        root = os.path.realpath(root)
        try:
            if os.path.commonpath([root, path]) == root:
                break
        except ValueError:
            continue
    else:
        return None, "the file is outside every allowed source root"
    if not os.path.isfile(path):
        return None, "no such file"
    return path, None


def resolve_local_folder(source_url: str) -> str:
    """Normalize a folder source_url (plain path or file:// URL) to a real
    path and enforce the deployment allowlist. Raises ValueError when
    folder sources are disabled or the path escapes every allowed root —
    without this, any signed-in user could point a dataset at an arbitrary
    server path and read it into their map."""
    path = source_url or ""
    if path.startswith("file://"):
        path = path[len("file://"):]
    path = os.path.realpath(os.path.expanduser(path))
    roots = allowed_folder_roots()
    if not roots:
        raise ValueError(
            "local-folder sources are disabled: set "
            "LATENTLAB_LOCAL_FOLDER_ROOTS (or DATASETS_PATH) to enable them"
        )
    for root in roots:
        if path == root or path.startswith(root.rstrip("/") + "/"):
            return path
    raise ValueError(
        f"folder {path!r} is outside the allowed roots "
        "(LATENTLAB_LOCAL_FOLDER_ROOTS / DATASETS_PATH)"
    )


#: Where the Docker stacks mount ``DATASETS_PATH`` inside the processing
#: server (``docker-compose*.yaml``). A legacy live-folder link stores the
#: HOST path; readers inside the container map it back to the mount.
CONTAINER_DATASETS_MOUNT = "/app/datasets"


def _host_container_twins(path: str) -> list:
    """``path`` plus its counterpart across the ``DATASETS_PATH`` ↔
    ``CONTAINER_DATASETS_MOUNT`` mapping, when the environment names the
    host path; just ``path`` otherwise."""
    out = [path]
    host_root = os.environ.get("DATASETS_PATH", "").strip()
    if host_root:
        host_root = os.path.expandvars(os.path.expanduser(host_root)).rstrip("/")
    if host_root:
        if path == host_root or path.startswith(host_root + "/"):
            out.append(CONTAINER_DATASETS_MOUNT + path[len(host_root):])
        elif path == CONTAINER_DATASETS_MOUNT or path.startswith(CONTAINER_DATASETS_MOUNT + "/"):
            out.append(host_root + path[len(CONTAINER_DATASETS_MOUNT):])
    return out


def dataset_local_roots(dataset) -> list:
    """The directories a dataset's items may legitimately point into with
    ``file://`` refs, as realpaths — EMPTY for anything that is not a file
    source (a CSV / sheet, a push stream, a Generate collection, a
    multipart upload to object storage). A git / Drive dataset's working
    tree; a ``folder`` source's allow-listed folder; a legacy live
    folder's watched path together with its host / container twin. The
    thumbnail renderer and the top-down labeller open a local ref only
    inside one of these (``contained_local_file``); a ``file://`` that
    arrived in a CSV cell has no root and is never opened."""
    source_type = (getattr(dataset, "source_type", None) or "").strip()
    data_type = (getattr(dataset, "data_type", None) or "").strip()
    dataset_id = getattr(dataset, "id", None)
    roots: list = []
    if source_type in ("git", "gdrive"):
        if dataset_id is not None:
            roots.append(working_tree_path(dataset_id))
    elif source_type == "folder":
        try:
            roots.append(resolve_local_folder(getattr(dataset, "source_url", None) or ""))
        except ValueError:
            pass
    elif not source_type and data_type == "live_folder":
        folder_path = (getattr(dataset, "folder_path", None) or "").strip()
        if folder_path:
            roots.extend(_host_container_twins(os.path.expanduser(folder_path)))
    return [os.path.realpath(r) for r in roots if r]


def contained_local_file(ref: Optional[str], roots) -> tuple:
    """``(real path, None)`` when ``ref`` — a ``file://`` URL or a bare
    path — names an existing regular file inside one of ``roots`` (symlinks
    resolved, the host ↔ container mapping applied), else ``(None,
    reason)``. Never raises; with no roots nothing is contained."""
    text = str(ref or "").strip()
    if not text:
        return None, "empty ref"
    path = text[len("file://"):] if text.startswith("file://") else text
    if not path or "://" in path:
        return None, "not a local file reference"
    real_roots = [os.path.realpath(r) for r in (roots or []) if r]
    if not real_roots:
        return None, "this dataset has no local file root"
    found = None
    for candidate in _host_container_twins(os.path.expanduser(path)):
        real = os.path.realpath(candidate)
        if os.path.isfile(real):
            found = real
            break
    if found is None:
        return None, "no such file"
    for root in real_roots:
        try:
            if os.path.commonpath([root, found]) == root:
                return found, None
        except ValueError:
            continue
    return None, "the file is outside the dataset's local roots"


def public_http_link(value) -> Optional[str]:
    """``value`` when it is an ``http://`` / ``https://`` URL — what a CSV
    cell or a push payload may put in an item's link — else None. A
    ``file://`` or any other scheme arriving in user data never becomes a
    link the viewer opens or a worker is asked to read; file sources
    build their own ``file://`` links from paths they walked."""
    text = str(value or "").strip()
    if text.lower().startswith(("http://", "https://")):
        return text
    return None


def push_source_path(source_type: str, dataset_id: int) -> str:
    return os.path.join(live_sources_root(), source_type, str(dataset_id))


def _latest_batch_millis(*dirs: str) -> Optional[int]:
    """Largest millisecond prefix among the ``<millis>-<suffix>.jsonl``
    batches in ``dirs`` (pending and processed), or None when there are
    none. Partner-supplied ids without that shape are ignored."""
    latest: Optional[int] = None
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            head, sep, _ = name.partition("-")
            if sep and head.isdigit():
                value = int(head)
                if latest is None or value > latest:
                    latest = value
    return latest


def ingest_push_batch(source_type: str, dataset_id: int, payload: dict) -> str:
    """Server-agnostic persistence for a pushed batch.

    Writes the batch as JSONL to
    ``${LIVE_SOURCES_PATH}/{source_type}/{dataset_id}/pending/{batch_id}.jsonl``
    and returns the assigned batch_id. Idempotent: a duplicate batch_id
    returns the same id without re-writing.

    The app server uses this so it doesn't have to import the
    processing-server adapter modules. Both servers see the same on-disk
    layout because they share the live_sources volume.
    """
    import json as _json
    import time as _time
    import uuid as _uuid

    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("payload.items must be a non-empty list")
    for it in items:
        if not isinstance(it, dict):
            raise ValueError("every item must be an object")
        if not (it.get("dedupKey") or it.get("_id")):
            raise ValueError("every item must carry dedupKey or _id")

    root = push_source_path(source_type, dataset_id)
    pending_dir = os.path.join(root, "pending")
    processed_dir = os.path.join(root, "processed")
    os.makedirs(pending_dir, exist_ok=True)
    os.makedirs(processed_dir, exist_ok=True)

    provided_id = payload.get("batch_id")
    if provided_id and provided_id[:13].isdigit():
        batch_id = provided_id
    else:
        millis = int(_time.time() * 1000)
        # Arrival order must not hinge on the filesystem clock. The adapter
        # merges pending batches in (mtime, filename) order, later wins —
        # but Linux stamps mtime from the coarse kernel clock (one jiffy,
        # 1–10 ms), so two batches written back to back tie on mtime on
        # any filesystem, and when they also share a millisecond the
        # random suffix decides, so a retraction could be overlaid by the
        # very record it retracts (seen as a flaky
        # test_fetch_changes_coalesces_pending_and_classifies_deletions on
        # the Lab's CI runners). Minting each id strictly after the newest
        # batch already on disk makes the filename alone order a dataset's
        # batches.
        latest = _latest_batch_millis(pending_dir, processed_dir)
        if latest is not None and millis <= latest:
            millis = latest + 1
        suffix = (provided_id or _uuid.uuid4().hex[:8])[:32]
        batch_id = f"{millis}-{suffix}"

    pending_path = os.path.join(pending_dir, f"{batch_id}.jsonl")
    processed_path = os.path.join(processed_dir, f"{batch_id}.jsonl")
    if os.path.exists(pending_path) or os.path.exists(processed_path):
        return batch_id

    tmp_path = pending_path + ".tmp"
    with open(tmp_path, "w") as f:
        for it in items:
            f.write(_json.dumps(it, separators=(",", ":")) + "\n")
    os.replace(tmp_path, pending_path)
    return batch_id


def soft_delete_push_items(source_type: str, dataset_id: int, item_ids: list[str]) -> str:
    """Persist a synthetic batch that retracts the listed items.

    Implementation: write a JSONL where each row is
    ``{"dedupKey": <id>, "activeCollected": false}``. The watcher's
    next tick translates these into deletions.
    """
    payload = {
        "items": [{"dedupKey": iid, "activeCollected": False} for iid in item_ids],
    }
    return ingest_push_batch(source_type, dataset_id, payload)


# ---------------------------------------------------------------------------
# Shared utilities (kept for backwards compatibility with code that
# imported them from this module before the adapter refactor)
# ---------------------------------------------------------------------------

import re

# `https://github.com/owner/repo(.git)?` — captures owner/repo for deep links.
_GITHUB_HOST_RE = re.compile(
    r"^https://github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)


def repos_root() -> str:
    """Root directory under which per-dataset working trees live."""
    return os.environ.get("GIT_REPOS_PATH", "/var/lib/latentlab/repos")


def working_tree_path(dataset_id: int) -> str:
    return os.path.join(repos_root(), str(dataset_id))


def github_blob_url(
    source_url: str,
    ref: str,
    rel_path: str,
    *,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
) -> Optional[str]:
    """Return a clickable github.com/.../blob/<ref>/<path> URL, or None.

    When ``start_line`` is provided, appends a ``#L<s>-L<e>`` fragment
    (or just ``#L<s>`` if ``end_line`` is None or equal to start) so
    the GitHub viewer scrolls to and highlights the range. Used by
    ADR-058 author chunks. ``end_line < start_line`` is silently
    swapped.

    Only handles `https://github.com/...` URLs — other hosts return None
    so callers can construct a `file://` link instead.
    """
    m = _GITHUB_HOST_RE.match((source_url or "").strip())
    if not m:
        return None
    owner = m.group("owner")
    repo = m.group("repo")
    safe_rel = rel_path.replace(os.sep, "/").lstrip("/")
    url = f"https://github.com/{owner}/{repo}/blob/{ref}/{safe_rel}"
    if start_line is None or start_line <= 0:
        return url
    if end_line is None or end_line <= 0 or end_line == start_line:
        return f"{url}#L{start_line}"
    if end_line < start_line:
        start_line, end_line = end_line, start_line
    return f"{url}#L{start_line}-L{end_line}"


def generate_webhook_secret() -> str:
    """Generate a fresh per-dataset HMAC secret for source webhooks."""
    return hashlib.sha256(os.urandom(32)).hexdigest()


# `https://drive.google.com/drive/folders/<id>` (with optional query) or
# `.../folders/<id>/...`; also tolerates a bare folder id.
_GDRIVE_FOLDER_RE = re.compile(
    r"(?:drive\.google\.com/(?:drive/)?(?:u/\d+/)?folders/|[?&]id=)"
    r"(?P<id>[A-Za-z0-9_-]{10,})",
    re.IGNORECASE,
)


def extract_drive_folder_id(source_url: str) -> Optional[str]:
    """Pull the folder id out of a Google Drive folder URL.

    Accepts the standard share URL shapes and a bare id (what you get
    if a user pastes just the id). Returns None when nothing id-shaped
    is present so callers can raise a clear error.
    """
    s = (source_url or "").strip()
    if not s:
        return None
    m = _GDRIVE_FOLDER_RE.search(s)
    if m:
        return m.group("id")
    # Bare id fallback: a single path-free token of id characters.
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", s):
        return s
    return None


def gdrive_file_view_url(file_id: str) -> Optional[str]:
    """Public Drive viewer URL for a file id, for Object `link` rows."""
    if not file_id:
        return None
    return f"https://drive.google.com/file/d/{file_id}/view"

"""Lazy file-byte resolution for the data-loading pipeline.

This module is deliberately dependency-light (stdlib + ``shared.utils.logging``
only) so unit tests can import it without the heavyweight optional
dependencies that ``processing_server.utils.data`` pulls in (pypdfium2,
google-cloud-storage, minio, docling, …).

The helpers here back the streaming behaviour described in ADR-050: bytes for
folder uploads are read on demand, per parser batch, instead of being
accumulated in a single ``raw_data`` list. That keeps peak memory bounded by
``PARSER_BATCH_SIZE * PARSER_MAX_CONCURRENT_BATCHES`` for the
``DOWNLOADING_DATA`` step regardless of total dataset size.

Source forms recognised by :func:`_resolve_to_bytes`:

- ``bytes``                        — passthrough
- ``str``                          — filesystem path (live folder)
- ``("cloud", cloud_key)`` tuple   — fetched from object storage on demand
- file-like / GCP ``storage.Blob`` — read via :func:`get_file_bytes_from_blob`
"""

from __future__ import annotations

import os
from typing import Any, Optional, Union

from shared.utils.logging import get_logger

logger = get_logger()


# Skip files larger than this when materializing bytes for the parser or
# legacy handlers. Default 256 MB protects against pathological inputs (build
# artifacts, large media in repos) that would otherwise blow up RAM. Set the
# env var to ``0`` to disable the guard.
MAX_FILE_BYTES_FOR_PROCESSING = int(
    os.environ.get("MAX_FILE_BYTES_FOR_PROCESSING", str(256 * 1024 * 1024))
)


def _read_path_bytes(
    path: str, max_bytes: int = MAX_FILE_BYTES_FOR_PROCESSING
) -> Optional[bytes]:
    """Read file bytes from disk lazily, skipping if oversized.

    Returns ``None`` for missing files, read errors, symbolic links (a link
    in a watched folder can point anywhere on this machine), or files larger
    than ``max_bytes`` (when ``max_bytes`` is non-zero).
    """
    try:
        if os.path.islink(path):
            logger.warning(f"Skipping {path}: symbolic links are not read")
            return None
        if max_bytes and os.path.getsize(path) > max_bytes:
            logger.warning(
                f"Skipping {path}: size exceeds MAX_FILE_BYTES_FOR_PROCESSING "
                f"({max_bytes} bytes)"
            )
            return None
        with open(path, "rb") as f:
            return f.read()
    except Exception as e:
        logger.warning(f"Failed to read {path}: {e}")
        return None


def _fetch_cloud_bytes(
    cloud_key: str, max_bytes: int = MAX_FILE_BYTES_FOR_PROCESSING
) -> Optional[bytes]:
    """Download object bytes from cloud storage on demand.

    Imports :mod:`shared.storage.operations` lazily so this module remains
    importable in environments without the S3 (minio) / GCS SDKs (e.g. CI for the
    routing/dispatch tests).
    """
    try:
        from shared.storage.operations import get_file
    except Exception as e:  # ImportError or downstream import failure
        logger.warning(f"shared.storage.operations unavailable: {e}")
        return None

    try:
        data = get_file(cloud_key)
        if data is None:
            return None
        if max_bytes and len(data) > max_bytes:
            logger.warning(
                f"Skipping cloud object {cloud_key}: size exceeds "
                f"MAX_FILE_BYTES_FOR_PROCESSING ({max_bytes} bytes)"
            )
            return None
        return data
    except Exception as e:
        logger.warning(f"Failed to fetch cloud object {cloud_key}: {e}")
        return None


def get_file_bytes_from_blob(blob: Any) -> Optional[bytes]:
    """Extract bytes from various blob types (bytes, str, GCP Blob, file-like).

    The GCP ``storage.Blob`` import is deferred so this helper still works in
    environments without ``google-cloud-storage`` installed.
    """
    try:
        if isinstance(blob, bytes):
            return blob
        if isinstance(blob, str):
            return blob.encode("utf-8")

        # GCP Blob check — deferred import to avoid hard dependency. Guard
        # that Blob is really a class: when the storage SDK is stubbed (test
        # suites replace google.cloud with a MagicMock), isinstance would
        # raise TypeError and the catch-all below would swallow the blob
        # instead of falling through to the file-like read() path.
        try:
            from google.cloud import storage as _gcp_storage
            _blob_cls = getattr(_gcp_storage, "Blob", None)
            if isinstance(_blob_cls, type) and isinstance(blob, _blob_cls):
                return blob.download_as_bytes()
        except ImportError:
            pass

        if hasattr(blob, "read"):
            return blob.read()

        logger.warning(f"Unknown blob type: {type(blob)}")
        return None
    except Exception as e:
        logger.error(f"Error extracting file bytes: {e}")
        return None


def _resolve_to_bytes(source: Union[bytes, str, tuple, Any]) -> Optional[bytes]:
    """Resolve a lazy source (cloud_key tuple, path, blob, or bytes) to bytes."""
    if source is None:
        return None
    if isinstance(source, bytes):
        return source
    if isinstance(source, tuple) and len(source) == 2 and source[0] == "cloud":
        return _fetch_cloud_bytes(source[1])
    if isinstance(source, str):
        # Treat plain strings as filesystem paths (live folder items).
        return _read_path_bytes(source)
    return get_file_bytes_from_blob(source)


def _get_item_bytes(item: dict) -> Optional[bytes]:
    """Get bytes for a ``raw_data`` item, reading from path / cloud lazily.

    Recognised item shapes (checked in order):

    1. ``{"path": "<filesystem path>"}``      — live folder
    2. ``{"cloud_key": "<storage object key>"}`` — S3 / GCS
    3. ``{"content": <bytes | blob>}``          — already-resolved
    """
    if "path" in item and item["path"]:
        return _read_path_bytes(item["path"])
    if "cloud_key" in item and item["cloud_key"]:
        return _fetch_cloud_bytes(item["cloud_key"])
    if "content" in item:
        return get_file_bytes_from_blob(item["content"])
    return None

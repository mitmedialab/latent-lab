"""Canonical file-extension allowlist and extension→MIME mapping.

Single source of truth for "which file extensions can this deployment
ingest". Both the processing server (live-URL / folder ingest) and the
app server (folder-upload validation) import from here so the two paths
accept exactly the same set — previously each maintained its own copy and
they drifted (gdrive accepted .mdx/.jsonl/.m/.mm that folder upload
rejected; the client accepted .conf/.jsx/.tsx that the app server's
hardcoded list rejected).

The Next.js client (TypeScript) cannot import this module at runtime, so
its allowlist in client/src/constants/index.ts must be kept in sync with
SUPPORTED_EXTENSIONS by hand — there is a pointer comment there. (A future
hardening step is to expose this set via an API endpoint the client
fetches, removing the manual sync entirely.)

The OCR parser microservice (ocr_parser_service/config.py) keeps its own
FILE_EXTENSION_MAP on purpose: it is a standalone service that doesn't
mount /shared and is meant to be independently deployable. The allowlists
here gate what ever reaches it.
"""
import os
from typing import Optional

# Extension → MIME type. Lowercase, leading-dot keys.
EXTENSION_TO_MIME: dict[str, str] = {
    # Text/Code
    ".py": "text/x-python",
    ".js": "text/javascript",
    ".jsx": "text/javascript",
    ".ts": "text/typescript",
    ".tsx": "text/typescript",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".mdx": "text/markdown",
    ".json": "application/json",
    ".jsonl": "application/json",
    ".toml": "text/plain",
    ".ini": "text/plain",
    ".cfg": "text/plain",
    ".conf": "text/plain",
    ".env": "text/plain",
    ".html": "text/html",
    ".css": "text/css",
    ".scss": "text/css",
    ".yaml": "text/x-yaml",
    ".yml": "text/x-yaml",
    ".xml": "text/xml",
    ".sh": "application/x-sh",
    ".bash": "application/x-sh",
    ".c": "text/x-c",
    ".cpp": "text/x-c++",
    ".h": "text/x-c",
    ".hpp": "text/x-c++",
    ".java": "text/x-java",
    ".rs": "text/x-rust",
    ".go": "text/x-go",
    ".sql": "text/plain",
    ".r": "text/plain",
    ".rb": "text/plain",
    ".php": "text/plain",
    ".swift": "text/plain",
    ".kt": "text/plain",
    ".scala": "text/plain",
    ".lua": "text/plain",
    ".pl": "text/plain",
    ".m": "text/plain",
    ".mm": "text/plain",
    # Rich text — handled by the processing server's legacy rtf_to_text
    # path (the OCR parser / docling does not support RTF), so it is
    # deliberately NOT in any PARSER_*_TYPES set.
    ".rtf": "application/rtf",
    # Spreadsheets
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    # Documents
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    # Images
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".heic": "image/heic",
    ".heif": "image/heif",
}

# The deployment-wide allowlist used by every ingest path.
SUPPORTED_EXTENSIONS: set[str] = set(EXTENSION_TO_MIME.keys())


def is_supported_extension(file_path: str) -> bool:
    """True if the file's extension is in the deployment allowlist."""
    ext = os.path.splitext(file_path)[1].lower()
    return ext in SUPPORTED_EXTENSIONS


def get_mime_for_extension(filename: str) -> Optional[str]:
    """Return the canonical MIME type for a filename's extension, or None."""
    ext = os.path.splitext(filename)[1].lower()
    return EXTENSION_TO_MIME.get(ext)

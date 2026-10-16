"""Which files the processing server sends to the OCR parser service.

Deliberately dependency-light (stdlib only) so unit tests can import it
without the heavyweight optional dependencies that
``processing_server.utils.data`` pulls in (pypdfium2, google-cloud-storage,
minio, httpx, …). Mirrors the design note at the top of ``file_io.py``.

The parser service (``ocr_parser_service/``, ADR-019) earns its round trip
on documents (docling layout analysis + OCR), spreadsheets and — when the
parser is the one captioning — images. For plain-text and code files its
``TextHandler`` is ``Path.read_text()`` followed by a 256-character
paragraph chunker whose output the pipeline then discards:
``get_data_from_folder`` keeps only the ``text`` and re-chunks it with
``tokenize_divide_text``, which is exactly what its legacy branch does with
the bytes it already has on disk (or in object storage). So routing a text
file through the parser buys nothing and costs one multipart POST per file
— and the cloud stack serialises those (``PARSER_BATCH_SIZE=1``, one batch
in flight), so a corpus of N text files is N sequential round trips to a
service that may be far away, overloaded or restarting. A 1,783-file
Markdown corpus sat in step 2 for more than two days that way (about two
minutes per file) when reading the files takes seconds.

Text files therefore skip the parser unless the parser is the one
embedding them (``PARSER_EMBEDS=true`` — the embed needs the text on the
parser's side) or the operator opts back in with ``PARSER_TEXT_FILES=true``.
Images still skip it under ``PARSER_VISION_EMBEDS=true`` (they are embedded
directly by the vision model instead of captioned), as before.
"""

from __future__ import annotations

import os
from typing import Optional


def _env_flag(name: str, default: str = "false") -> bool:
    return os.environ.get(name, default).strip().lower() == "true"


# Let the parser generate embeddings (Ollama) instead of the main provider.
PARSER_EMBEDS = _env_flag("PARSER_EMBEDS")
# Embed standalone images directly with the vision model (skip parser captioning).
PARSER_VISION_EMBEDS = _env_flag("PARSER_VISION_EMBEDS")
# Send plain-text / code files to the parser service as well (see module doc).
PARSER_TEXT_FILES = _env_flag("PARSER_TEXT_FILES")


# File types supported by the Universal Parser Service
# Text/Code files
PARSER_TEXT_TYPES = {
    "text/plain", "text/x-python", "text/javascript", "text/typescript",
    "text/html", "text/css", "text/markdown", "text/x-yaml", "text/xml",
    "application/json", "application/javascript", "application/x-sh",
    "text/x-c", "text/x-c++", "text/x-java", "text/x-rust", "text/x-go",
}

# Spreadsheet types
PARSER_SPREADSHEET_TYPES = {
    "text/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

# Document types
PARSER_DOCUMENT_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
}

# Image types (for parser-based image processing)
PARSER_IMAGE_TYPES = {
    "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp",
    "image/bmp", "image/tiff", "image/heic", "image/heif",
}

# All types supported by the parser service
ALL_PARSER_SUPPORTED_TYPES = (
    PARSER_TEXT_TYPES
    | PARSER_SPREADSHEET_TYPES
    | PARSER_DOCUMENT_TYPES
    | PARSER_IMAGE_TYPES
)


# Reasons ``parser_skip_reason`` gives for keeping a file away from the parser.
SKIP_UNSUPPORTED = "unsupported"   # the parser has no handler for this type
SKIP_VISION_EMBED = "vision-embed"  # image embedded directly (PARSER_VISION_EMBEDS)
SKIP_TEXT = "text"                  # plain text / code: read directly instead


def is_parser_supported_type(mime_type: Optional[str]) -> bool:
    """Check if a MIME type is supported by the parser service."""
    if not mime_type:
        return False
    return mime_type in ALL_PARSER_SUPPORTED_TYPES


def parser_skip_reason(
    mime_type: Optional[str],
    *,
    parser_embeds: Optional[bool] = None,
    vision_embeds: Optional[bool] = None,
    text_files: Optional[bool] = None,
) -> Optional[str]:
    """Why a file of ``mime_type`` should NOT be sent to the parser service.

    Returns ``None`` when the file should go to the parser, else one of the
    ``SKIP_*`` reasons. The keyword overrides exist for tests; callers in the
    server rely on the module-level env flags.
    """
    parser_embeds = PARSER_EMBEDS if parser_embeds is None else parser_embeds
    vision_embeds = PARSER_VISION_EMBEDS if vision_embeds is None else vision_embeds
    text_files = PARSER_TEXT_FILES if text_files is None else text_files

    if not is_parser_supported_type(mime_type):
        return SKIP_UNSUPPORTED
    if mime_type in PARSER_IMAGE_TYPES and vision_embeds:
        return SKIP_VISION_EMBED
    if mime_type in PARSER_TEXT_TYPES and not parser_embeds and not text_files:
        return SKIP_TEXT
    return None

"""Content identity (redesign spec §2.1).

The content hash is the pipeline's identity for "what work needs doing":
same hash → no-op, new hash for a known native_id → modified (targeted
invalidation), unknown native_id whose hash matches something retracted in
the same batch → rename (relink, don't reprocess).
"""

import hashlib


def content_hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash_text(text: str) -> str:
    # NFC-agnostic on purpose: sources deliver bytes; text-mode deliveries
    # hash the UTF-8 encoding so the same string always keys the same work.
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

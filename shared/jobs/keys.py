"""Content keys for idempotent job steps.

A step's key is a stable hash of (kind, inputs, params). Re-enqueueing a DAG
re-submits every step, but a step whose key already has a ``done`` job row is
satisfied and skips — checkpointing falls out of identity, not state files.
"""

import hashlib
import json


def content_key(kind: str, inputs: dict | None = None, params: dict | None = None) -> str:
    """Stable sha256 over kind + canonicalized inputs/params.

    Canonicalization: JSON with sorted keys, no whitespace variance, and
    non-JSON-native values coerced via ``default=str`` (so timestamps and
    Paths don't silently make identical work look distinct in a way that
    depends on repr randomness — but callers should still pass hashes and
    ids, not rich objects).
    """
    blob = json.dumps(
        {"kind": kind, "inputs": inputs or {}, "params": params or {}},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()

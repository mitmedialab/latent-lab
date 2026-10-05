"""Pin the MCP-vendored PipelineSettings to the canonical shared copy.

The MCP submodule (``python/src/latentlab/mcp/``) is shipped as
part of the ``latentlab`` PyPI distribution and must be importable
standalone — `pip install latentlab` doesn't pull the rest of the
LatentLab tree. So we can't import
``shared.ai_client.settings_schema`` from it. Instead, the MCP
submodule vendors its own copy of the file.

That copy must stay byte-equivalent to the canonical one in
``shared/ai_client/settings_schema.py``, otherwise:
  - the LLM sees a stale tool input schema in the MCP host
  - server-side validation rejects fields the client thinks are
    valid (or vice-versa) — silent footgun

This test catches that drift before the divergence ever leaves a
PR. If it fails, the fix is almost always ``cp
shared/ai_client/settings_schema.py
python/src/latentlab/mcp/settings_schema.py``.
"""

from __future__ import annotations

import hashlib
import os


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _file_sha256(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def test_mcp_vendored_settings_schema_matches_canonical():
    canonical = os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py")
    vendored = os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "settings_schema.py")

    assert os.path.isfile(canonical), f"canonical schema missing: {canonical}"
    assert os.path.isfile(vendored), f"vendored MCP schema missing: {vendored}"

    canonical_hash = _file_sha256(canonical)
    vendored_hash = _file_sha256(vendored)

    if canonical_hash != vendored_hash:
        # Print the diff source paths so the contributor knows what
        # to fix without guessing.
        raise AssertionError(
            "MCP-vendored settings_schema.py drifted from the canonical "
            "shared/ai_client/settings_schema.py.\n\n"
            f"  canonical sha256: {canonical_hash}\n"
            f"  vendored  sha256: {vendored_hash}\n\n"
            f"Run:\n  cp {canonical} {vendored}\n"
            "to bring them back in sync. (Or update both deliberately "
            "if the schema is intentionally changing.)"
        )

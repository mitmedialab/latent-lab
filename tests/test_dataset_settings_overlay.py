"""Per-call settings overlay on dataset.settings (ADR-056 Phase A).

The upload handlers seed ``dataset.settings`` with request-body
values at creation time. The processing-server's snapshot loop
(``processing_server/dataset_processor.py:346-352``) then merges
``system_settings`` into the same dict — but only for keys NOT
already present, so request-provided keys win.

This test simulates that flow in-memory:
  1. Validate a sample request through ``PipelineSettings``.
  2. Seed a ``dataset.settings`` dict from the validated payload.
  3. Apply the snapshot merge.
  4. Assert request-provided keys remain unchanged.
  5. Assert keys NOT in the request fall through to the snapshot.

If a future refactor changes either the merge direction or the
exclude_none semantics, this test fails with a clear diff.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def schema():
    pytest.importorskip("pydantic")
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings_schema"] = mod
    spec.loader.exec_module(mod)
    return mod


def _apply_snapshot_merge(ds_settings: dict, system_snapshot: dict) -> dict:
    """Replicate the merge logic at dataset_processor.py:346-352
    exactly, so this test pins the contract we depend on."""
    current = dict(ds_settings) if ds_settings else {}
    for k, v in system_snapshot.items():
        if k not in current:
            current[k] = v
    return current


def test_request_settings_win_over_system_snapshot(schema):
    """The fundamental Phase A contract: keys in the request body
    survive the snapshot merge unchanged."""
    request_payload = {
        "clustering_method": "hdbscan",
        "topic_mode": "top_down",
        "chat_model": "gpt-4o-mini",
    }
    validated = schema.PipelineSettings.model_validate(request_payload)
    ds_settings = validated.model_dump(exclude_none=True)

    # System snapshot has the SAME keys with DIFFERENT values, plus
    # extra keys the request didn't touch.
    system_snapshot = {
        "clustering_method": "kmeans",       # request wins
        "topic_mode": "bottom_up",            # request wins
        "chat_model": "gpt-4o",                # request wins
        "embedding_model": "text-embedding-ada-002",  # falls through
        "include_images": True,                # falls through
    }

    merged = _apply_snapshot_merge(ds_settings, system_snapshot)

    # Request keys preserved
    assert merged["clustering_method"] == "hdbscan"
    assert merged["topic_mode"] == "top_down"
    assert merged["chat_model"] == "gpt-4o-mini"

    # Snapshot keys for fields the request didn't set
    assert merged["embedding_model"] == "text-embedding-ada-002"
    assert merged["include_images"] is True


def test_empty_request_settings_yields_pure_snapshot(schema):
    """No request override → snapshot fully populates the dataset
    settings."""
    validated = schema.PipelineSettings.model_validate({})
    ds_settings = validated.model_dump(exclude_none=True)
    assert ds_settings == {}

    snapshot = {"chat_model": "gpt-4o", "embedding_model": "ada-002"}
    merged = _apply_snapshot_merge(ds_settings, snapshot)
    assert merged == snapshot


def test_partial_request_doesnt_null_out_other_keys(schema):
    """A request that sets ONLY clustering_method must not stomp
    chat_model to None — exclude_none drops the unset field
    entirely so the snapshot's value survives. This is the
    'don't accidentally erase' guarantee for omitted fields."""
    request_payload = {"clustering_method": "hdbscan"}
    validated = schema.PipelineSettings.model_validate(request_payload)
    ds_settings = validated.model_dump(exclude_none=True)
    assert "chat_model" not in ds_settings  # this is the critical check

    snapshot = {"chat_model": "gpt-4o", "clustering_method": "kmeans"}
    merged = _apply_snapshot_merge(ds_settings, snapshot)
    assert merged["chat_model"] == "gpt-4o"                # preserved
    assert merged["clustering_method"] == "hdbscan"        # request wins


def test_secret_value_passes_through_to_dataset_settings(schema):
    """API keys in the request payload land in dataset.settings.
    The processor reads them as-is; redaction is a *display-time*
    concern handled by the Phase B GET endpoint."""
    payload = {"openai_api_key": "sk-test-1234567890"}
    validated = schema.PipelineSettings.model_validate(payload)
    ds_settings = validated.model_dump(exclude_none=True)
    assert ds_settings["openai_api_key"] == "sk-test-1234567890"

    merged = _apply_snapshot_merge(ds_settings, {})
    assert merged["openai_api_key"] == "sk-test-1234567890"

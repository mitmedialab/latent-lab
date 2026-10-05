"""Validation behavior of the canonical PipelineSettings schema (ADR-056).

This is the source-of-truth Pydantic model that's shared by the
upload endpoints, the future per-user settings endpoint, and the
MCP tool input schemas. Drift between any of those consumers is a
separate problem — see test_mcp_settings_schema_parity. Here we
just pin the model's behavior: known keys + valid values pass;
unknown keys + bad values fail loud.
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
    """Load shared.ai_client.settings_schema without dragging in the
    rest of the AI provider machinery (which expects a DB at import
    time)."""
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


def test_empty_dict_validates(schema):
    """Omitting every field is fine — every key falls through."""
    m = schema.PipelineSettings.model_validate({})
    assert m.model_dump(exclude_none=True) == {}


def test_known_keys_accepted(schema):
    m = schema.PipelineSettings.model_validate({
        "chat_model": "gpt-4o-mini",
        "embedding_model": "text-embedding-3-large",
        "topic_mode": "top_down",
        "clustering_method": "hdbscan",
        "hdbscan_min_cluster_size_pct": 0.01,
        "include_images": False,
    })
    out = m.model_dump(exclude_none=True)
    assert out["topic_mode"] == "top_down"
    assert out["clustering_method"] == "hdbscan"
    assert out["hdbscan_min_cluster_size_pct"] == 0.01
    assert out["include_images"] is False


def test_unknown_key_rejected(schema):
    """Typos / made-up keys must fail loud — agents that ship a
    misspelled setting should see the error immediately, not have
    it silently dropped at the server boundary."""
    with pytest.raises(Exception):  # pydantic.ValidationError
        schema.PipelineSettings.model_validate({"chat_modle": "gpt-4o"})


def test_global_only_key_rejected(schema):
    """Deploy-config keys (OCR_PARSING, GIT_REPOS_PATH, etc.) aren't
    on the model — passing one is treated as an unknown key, which
    the extra='forbid' config rejects."""
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"OCR_PARSING": True})


def test_wrong_type_rejected(schema):
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"include_images": "yes-please"})


def test_invalid_enum_value_rejected(schema):
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"clustering_method": "magic"})
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"chat_provider": "made-up-provider"})


def test_out_of_bounds_number_rejected(schema):
    # hdbscan_min_cluster_size_pct is 0.001..25.0 (percent semantics — the
    # old 0.5 ceiling assumed a fraction and made the system default of 5
    # unexpressible; see settings_schema.py).
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"hdbscan_min_cluster_size_pct": 25.1})
    with pytest.raises(Exception):
        schema.PipelineSettings.model_validate({"hdbscan_min_cluster_size_pct": 0.0})
    # Values legal under percent semantics must validate.
    schema.PipelineSettings.model_validate({"hdbscan_min_cluster_size_pct": 0.9})
    schema.PipelineSettings.model_validate({"hdbscan_min_cluster_size_pct": 5})


def test_secret_keys_helper_returns_provider_keys(schema):
    """secret_keys() is what Phase B's GET handler uses to know which
    values to redact. Verify it covers the provider keys we expect."""
    out = schema.secret_keys()
    expected = {
        "openai_api_key", "azure_openai_api_key", "anthropic_api_key",
        "gemini_api_key", "cohere_api_key", "huggingface_api_token",
    }
    assert expected.issubset(out)
    # Non-secret keys must not be in the set.
    assert "chat_model" not in out
    assert "topic_mode" not in out


def test_global_only_keys_listed(schema):
    """GLOBAL_ONLY_KEYS is the set of deploy-config keys the user
    tier should reject. Spot-check the obvious entries."""
    assert "OCR_PARSING" in schema.GLOBAL_ONLY_KEYS
    assert "AUTH_SECRET" in schema.GLOBAL_ONLY_KEYS
    assert "PUBLIC_BASE_URL" in schema.GLOBAL_ONLY_KEYS
    # And per-user keys are NOT in it (they live on PipelineSettings).
    assert "chat_model" not in schema.GLOBAL_ONLY_KEYS
    assert "openai_api_key" not in schema.GLOBAL_ONLY_KEYS


def test_exclude_none_drops_unset_fields(schema):
    """The processor's snapshot loop merges keys IF they're present
    in dataset.settings. We must serialize with exclude_none so
    omitted fields don't become explicit-None and stomp the
    snapshot's fallback values."""
    m = schema.PipelineSettings.model_validate({"clustering_method": "hdbscan"})
    out = m.model_dump(exclude_none=True)
    assert out == {"clustering_method": "hdbscan"}
    assert "chat_model" not in out
    assert "openai_api_key" not in out

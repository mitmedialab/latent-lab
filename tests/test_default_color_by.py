"""Server side of the owner-set default colouring (ADR-079).

Pins, without a database:

* the ``PipelineSettings.default_color_by`` normalizer (strip, ``''`` →
  ``None``, non-string, 255 cap, round-trip) and its vendored MCP copy;
* an AST guard that ``update_dataset_settings`` normalizes the key through
  ``PipelineSettings``, answers 422, and MERGES ``None`` (the reset);
* that the public dataset record (``public_mapping_to_dict``) still carries
  ``default_color_by`` and ``timeline_field`` — non-owners read the owner's
  choice off that record — while provider API keys stay redacted.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_SERVER = os.path.join(REPO_ROOT, "app_server")


@pytest.fixture(scope="module")
def schema():
    """Load the canonical schema file directly (same trick as
    test_timeline_field.py) so the real ``shared`` package — which connects
    to a DB at import — stays out of the picture."""
    pytest.importorskip("pydantic")
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings_schema"] = mod
    spec.loader.exec_module(mod)
    return mod


# --- PipelineSettings.default_color_by normalizer ---------------------------

def test_default_color_by_default_is_none(schema):
    m = schema.PipelineSettings.model_validate({})
    assert m.default_color_by is None
    assert "default_color_by" not in m.model_dump(exclude_none=True)


@pytest.mark.parametrize("raw, expected", [
    ("cluster", "cluster"),
    ("group", "group"),
    ("  year ", "year"),
    ("Cosine: climate", "Cosine: climate"),
])
def test_default_color_by_keeps_the_name_stripped(schema, raw, expected):
    m = schema.PipelineSettings(default_color_by=raw)
    assert m.default_color_by == expected
    assert m.model_dump(exclude_none=True) == {"default_color_by": expected}


@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_default_color_by_empty_means_built_in(schema, raw):
    assert schema.PipelineSettings(default_color_by=raw).default_color_by is None


def test_default_color_by_rejects_non_strings(schema):
    with pytest.raises(TypeError):
        schema.PipelineSettings(default_color_by=12)
    with pytest.raises(TypeError):
        schema.PipelineSettings(default_color_by=["cluster"])


def test_default_color_by_length_cap(schema):
    schema.PipelineSettings(default_color_by="x" * 255)
    with pytest.raises(Exception):  # pydantic.ValidationError
        schema.PipelineSettings(default_color_by="x" * 256)


def test_default_color_by_round_trips_and_is_not_secret(schema):
    m = schema.PipelineSettings.model_validate({"default_color_by": " region "})
    again = schema.PipelineSettings.model_validate(m.model_dump(exclude_none=True))
    assert again.default_color_by == "region"
    assert "default_color_by" in schema.PipelineSettings.model_json_schema()["properties"]
    assert "default_color_by" not in schema.secret_keys()


def test_vendored_mcp_schema_has_default_color_by():
    vendored = os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "settings_schema.py")
    with open(vendored, encoding="utf-8") as f:
        assert "default_color_by" in f.read()


# --- update_dataset_settings wiring (static; main.py is too heavy to import)

def test_update_dataset_settings_normalizes_default_color_by():
    path = os.path.join(APP_SERVER, "main.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "update_dataset_settings"
    )
    body = ast.get_source_segment(src, fn)
    assert '"default_color_by" in body' in body
    assert "PipelineSettings(" in body
    assert 'detail=f"Invalid default_color_by: ' in body
    # None must be MERGED (reset to the built-in default), never dropped.
    assert '{**body, "default_color_by": normalized_default_color_by}' in body


# --- the public dataset record keeps the viewing defaults -------------------

@pytest.fixture(scope="module")
def dict_utils():
    spec = importlib.util.spec_from_file_location(
        "app_server_dict_utils",
        os.path.join(APP_SERVER, "utils", "dict_utils.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_public_record_carries_viewing_defaults_but_no_keys(dict_utils):
    record = {
        "id": 7,
        "slug": "papers",
        "webhook_secret": "shh",
        "settings": {
            "default_color_by": "year",
            "timeline_field": "year",
            "clustering_methods": ["hdbscan"],
            "openai_api_key": "sk-nope",
            "anthropic_api_key": "sk-ant-nope",
        },
    }
    out = dict_utils.public_mapping_to_dict(record)
    assert "webhook_secret" not in out
    assert out["settings"]["default_color_by"] == "year"
    assert out["settings"]["timeline_field"] == "year"
    assert out["settings"]["clustering_methods"] == ["hdbscan"]
    assert "openai_api_key" not in out["settings"]
    assert "anthropic_api_key" not in out["settings"]

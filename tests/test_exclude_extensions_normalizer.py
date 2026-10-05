"""ADR-059: server-side normalization for PipelineSettings.exclude_extensions.

The settings model accepts whatever the user types — case-mixed, with
or without leading dots, with whitespace, duplicates, empties — and
stores a canonical form (lowercase, leading-dot, deduplicated, sorted).
This test pins that contract so a future refactor of the validator
doesn't silently break the upload-form / settings-drawer round trip.

If this test fails after changing the validator, the change is either:
  - intentional (update test + flag a UI-visible behavior diff in PR), or
  - unintentional (the validator is now wrong)

Uses importlib to load the schema standalone so we avoid pulling in
shared.ai_client.__init__ (which imports aiohttp etc., not present in
the unit-test image).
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


def test_none_passes_through(schema):
    s = schema.PipelineSettings()
    assert s.exclude_extensions is None


def test_empty_list_stays_empty(schema):
    s = schema.PipelineSettings(exclude_extensions=[])
    assert s.exclude_extensions == []


def test_lowercase_and_dot_prefix(schema):
    s = schema.PipelineSettings(exclude_extensions=["JSON", "CSV"])
    assert s.exclude_extensions == [".csv", ".json"]


def test_dot_prefix_preserved_when_present(schema):
    s = schema.PipelineSettings(exclude_extensions=[".json", ".CSV"])
    assert s.exclude_extensions == [".csv", ".json"]


def test_strip_whitespace_drop_empties(schema):
    s = schema.PipelineSettings(exclude_extensions=["  .ts  ", "", "  ", ".tsx"])
    assert s.exclude_extensions == [".ts", ".tsx"]


def test_deduplication(schema):
    s = schema.PipelineSettings(
        exclude_extensions=[".json", "JSON", ".JSON", "  json  "]
    )
    assert s.exclude_extensions == [".json"]


def test_sorted_output(schema):
    """Two equivalent-but-different inputs produce the same persisted
    form. Settings PATCH idempotency depends on this — the UI compares
    'changed' by structural equality, so the server has to return a
    canonical shape."""
    a = schema.PipelineSettings(exclude_extensions=[".json", ".csv"]).exclude_extensions
    b = schema.PipelineSettings(exclude_extensions=["CSV", "JSON"]).exclude_extensions
    assert a == b == [".csv", ".json"]


def test_non_string_rejected(schema):
    """Type confusion at the wire shouldn't reach the adapter. The
    validator raises so the PATCH/POST returns 422 with a clear error."""
    with pytest.raises(Exception):
        schema.PipelineSettings(exclude_extensions=[".json", 123])


def test_period_only_is_kept(schema):
    """ADR-059 resolved Q2: we don't enforce a minimum length. Typing
    "." excludes every file with an extension — a self-correcting
    foot-gun, not a 422-worthy bug."""
    s = schema.PipelineSettings(exclude_extensions=["."])
    assert s.exclude_extensions == ["."]


def test_canonical_round_trip_via_model_dump(schema):
    """The settings payload as it lands in dataset.settings JSON
    must round-trip back through the validator unchanged. If this
    breaks, an idle PATCH (saving the form without changes) would
    appear to change the stored value."""
    canonical = schema.PipelineSettings(
        exclude_extensions=["JSON", "csv", ".TS"]
    ).model_dump(exclude_none=True)
    revalidated = schema.PipelineSettings.model_validate(canonical)
    assert revalidated.exclude_extensions == canonical["exclude_extensions"]

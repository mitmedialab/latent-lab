"""The deployment default engine resolver (ADR-078, ``shared/engine_routing.py``).

Pins, without a database or the FastAPI app:

- precedence of the deployment tier: homescreen AI Settings
  ``default_engine`` → ``LATENTLAB_DEFAULT_ENGINE`` → the built-in ``v2``
  (phase P of ADR-078), with unrecognised values at either tier skipped
  (never read as v2 — pinned with the built-in forced to legacy);
- precedence of the tiers above it: an explicit request ``settings.engine``
  beats a user / tenant AI Settings pin beats the deployment default;
- the per-door parity table: the default moves only the doors at ingest
  parity (CSV / Google Sheets, partner push, Generate); live URL sources go
  to v2 on an explicit ask only; folder uploads, local live folders and the
  Algorithmic Mirror merge have no v2 lane — an explicit request is refused
  with ``EngineUnavailable`` and a stale AI Settings pin is normalised to
  legacy, so no door can create a row flagged v2 that the legacy poller
  would skip forever (the bug the per-request-only check hid);
- author-level chunking refuses v2 on a live URL dataset (no v2 author
  lane — the same refusal ``make migrate-v2`` makes);
- ``apply_engine_decision`` never touches a legacy seed that carries no
  ``engine`` key (``LATENTLAB_DEFAULT_ENGINE=legacy`` ⇒ legacy datasets'
  settings are byte-identical to before the knob existed).

The door-level routing against the real app is ``test_default_engine_doors.py``.
"""

from __future__ import annotations

import importlib
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


@pytest.fixture()
def er(monkeypatch):
    """A fresh view of the module with the environment variable unset."""
    monkeypatch.delenv("LATENTLAB_DEFAULT_ENGINE", raising=False)
    return importlib.import_module("shared.engine_routing")


# ── deployment tier ──────────────────────────────────────────────────


def test_builtin_default_is_v2(er):
    assert er.get_default_engine(system={}) == "v2"
    assert er.BUILTIN_DEFAULT_ENGINE == "v2"


def test_env_legacy_is_the_one_line_opt_out(er, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    assert er.get_default_engine(system={}) == "legacy"
    for door in ("sheet", "tenant-push", "generate", "live-url", "folder", "live-folder", "mirror"):
        d = er.decide_engine(door, system={})
        assert d.engine == "legacy" and d.source == "deployment" and d.note is None, door
        # Nothing about a legacy dataset's settings changes.
        assert er.apply_engine_decision(None, d) is None
        assert er.apply_engine_decision({"topic_mode": "top_down"}, d) == {"topic_mode": "top_down"}


def test_env_var_sets_the_default(er, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    assert er.get_default_engine(system={}) == "v2"
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", " Legacy ")
    assert er.get_default_engine(system={}) == "legacy"


def test_ai_settings_override_the_env_var(er, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    assert er.get_default_engine(system={"default_engine": "legacy"}) == "legacy"
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    assert er.get_default_engine(system={"default_engine": "v2"}) == "v2"


@pytest.mark.parametrize("bad", ["v3", "V2!", "yes", "1", "true", 7])
def test_unrecognised_values_are_skipped_never_read_as_v2(er, monkeypatch, bad):
    # A bad stored value falls through to the env var, a bad env var to the
    # built-in default (forced to legacy here so "skipped" is observable).
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    assert er.get_default_engine(system={"default_engine": bad}) == "v2"
    monkeypatch.setattr(er, "BUILTIN_DEFAULT_ENGINE", "legacy")
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", str(bad))
    assert er.get_default_engine(system={}) == "legacy"


def test_empty_stored_value_means_unset(er, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    assert er.get_default_engine(system={"default_engine": ""}) == "v2"
    assert er.get_default_engine(system={"default_engine": None}) == "v2"


def test_live_system_settings_are_read_when_no_dict_is_passed(er, monkeypatch):
    settings_mod = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(settings_mod, "get_system_settings", lambda: {"default_engine": "v2"})
    assert er.get_default_engine() == "v2"
    monkeypatch.setattr(settings_mod, "get_system_settings", lambda: {})
    assert er.get_default_engine() == "v2"


def test_normalize_engine(er):
    assert er.normalize_engine("v2") == "v2"
    assert er.normalize_engine(" LEGACY ") == "legacy"
    assert er.normalize_engine("") is None
    assert er.normalize_engine(None) is None
    assert er.normalize_engine("v1") is None


# ── the parity table ─────────────────────────────────────────────────


def test_every_registered_door_has_a_parity_row(er):
    from shared import app_registry as reg

    doors = {
        reg.UPLOAD_SHEET, reg.UPLOAD_FOLDER, reg.UPLOAD_LIVE_URL,
        reg.UPLOAD_LIVE_FOLDER, reg.UPLOAD_MIRROR, reg.UPLOAD_GENERATE,
        reg.UPLOAD_TENANT_PUSH, reg.UPLOAD_MAIL,
    }
    assert set(er.DOOR_V2_SUPPORT) == doors
    for door, (level, reason) in er.DOOR_V2_SUPPORT.items():
        assert level in (er.V2_DEFAULT, er.V2_EXPLICIT, er.V2_NONE)
        # A door the default leaves on legacy must say why.
        assert (reason is None) == (level == er.V2_DEFAULT), door


def test_parity_levels_match_the_audit(er):
    """ADR-078's matrix in one assertion: flipping a row is a deliberate edit."""
    level = {door: lvl for door, (lvl, _) in er.DOOR_V2_SUPPORT.items()}
    assert level["sheet"] == er.V2_DEFAULT
    assert level["tenant-push"] == er.V2_DEFAULT
    assert level["generate"] == er.V2_DEFAULT
    assert level["live-url"] == er.V2_EXPLICIT
    assert level["folder"] == er.V2_NONE
    assert level["live-folder"] == er.V2_DEFAULT   # ADR-081 phase 4
    assert level["mirror"] == er.V2_NONE


# ── the folder source: filescape's door (ADR-081) ────────────────────


def test_folder_source_has_its_own_row_on_the_live_url_door(er):
    """``POST /create-live-url-dataset`` serves several adapters; the local
    ``folder`` source — the one the filescape desktop app creates every
    landscape through — answers with its own parity row, at the default
    since ADR-081 phase 4."""
    assert er.door_v2_support("live-url", "folder") == er.LIVE_SOURCE_V2_SUPPORT["folder"]
    assert er.LIVE_SOURCE_V2_SUPPORT["folder"] == (er.V2_DEFAULT, None)
    # Other adapters, and other doors, are untouched by the source type.
    assert er.door_v2_support("live-url", "git") == er.DOOR_V2_SUPPORT["live-url"]
    assert er.door_v2_support("live-url") == er.DOOR_V2_SUPPORT["live-url"]
    assert er.door_v2_support("sheet", "folder") == er.DOOR_V2_SUPPORT["sheet"]
    for level, reason in er.LIVE_SOURCE_V2_SUPPORT.values():
        assert level in (er.V2_DEFAULT, er.V2_EXPLICIT, er.V2_NONE)
        assert (reason is None) == (level == er.V2_DEFAULT)


def test_folder_source_follows_the_default_and_git_does_not(er):
    assert er.decide_engine("live-url", system={}, source_type="folder").is_v2
    d = er.decide_engine("live-url", system={"default_engine": "v2"}, source_type="folder")
    assert d.is_v2 and d.source == "deployment" and d.note is None
    assert not er.decide_engine("live-url", system={}, source_type="git").is_v2
    # What filescape sends is still honoured as a request.
    asked = er.decide_engine(
        "live-url", request_overrides={"engine": "v2"}, settings_seed={"engine": "v2"},
        system={}, source_type="folder",
    )
    assert asked.is_v2 and asked.source == "request"


def test_legacy_knob_keeps_the_folder_doors_on_legacy(er, monkeypatch):
    """``LATENTLAB_DEFAULT_ENGINE=legacy`` (or the admin AI Setting) is the
    way back: both folder doors stay on the 12-step pipeline."""
    for system in ({"default_engine": "legacy"},):
        assert not er.decide_engine("live-url", system=system, source_type="folder").is_v2
        assert not er.decide_engine("live-folder", system=system).is_v2
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    assert not er.decide_engine("live-folder", system={}).is_v2
    # An explicit request, or a user pin, still decides either way.
    assert er.decide_engine(
        "live-url", request_overrides={"engine": "v2"}, settings_seed={"engine": "v2"},
        system={}, source_type="folder",
    ).is_v2
    assert not er.decide_engine(
        "live-folder", settings_seed={"engine": "legacy"}, system={"default_engine": "v2"}
    ).is_v2


def test_unregistered_door_fails_closed(er):
    level, reason = er.door_v2_support("no-such-door")
    assert level == er.V2_NONE and reason


# ── decide_engine: knob unset ────────────────────────────────────────


@pytest.mark.parametrize("door", ["sheet", "tenant-push", "generate", "live-folder"])
def test_knob_unset_doors_at_parity_are_v2(er, door):
    d = er.decide_engine(door, system={})
    assert d.is_v2 and d.source == "builtin" and d.note is None


@pytest.mark.parametrize("door", ["live-url", "folder", "mirror"])
def test_knob_unset_doors_without_parity_stay_legacy_with_a_reason(er, door):
    d = er.decide_engine(door, system={})
    assert d.engine == "legacy" and not d.is_v2
    assert d.source == "door" and d.note == er.DOOR_V2_SUPPORT[door][1]


# ── decide_engine: knob = v2 ─────────────────────────────────────────


@pytest.mark.parametrize("door", ["sheet", "tenant-push", "generate", "live-folder"])
def test_knob_v2_moves_the_doors_at_parity(er, door):
    d = er.decide_engine(door, system={"default_engine": "v2"})
    assert d.is_v2 and d.source == "deployment" and d.note is None


@pytest.mark.parametrize("door", ["live-url", "folder", "mirror"])
def test_knob_v2_leaves_the_other_doors_on_legacy_with_a_reason(er, door, monkeypatch):
    for system, env in (({"default_engine": "v2"}, None), ({}, "v2")):
        if env:
            monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", env)
        d = er.decide_engine(door, system=system)
        assert d.engine == "legacy"
        assert d.source == "door"
        assert d.note == er.DOOR_V2_SUPPORT[door][1]
        assert d.note in er.describe_decision(d)


# ── decide_engine: the tiers above the default ───────────────────────


def test_explicit_request_legacy_beats_a_v2_default(er):
    d = er.decide_engine(
        "sheet", request_overrides={"engine": "legacy"}, settings_seed={"engine": "legacy"},
        system={"default_engine": "v2"},
    )
    assert d.engine == "legacy" and d.source == "request"


def test_explicit_request_v2_beats_a_legacy_default_where_a_lane_exists(er):
    for door in ("sheet", "live-url", "tenant-push"):
        d = er.decide_engine(
            door, request_overrides={"engine": "v2"}, settings_seed={"engine": "v2"}, system={}
        )
        assert d.is_v2 and d.source == "request", door


def test_user_pin_v2_routes_doors_with_a_lane(er):
    """A user / tenant AI Settings pin reaches the merged seed but not the
    request body. It used to route live URL datasets and silently stamp
    (without routing) CSV ones; now both route."""
    for door in ("sheet", "live-url"):
        d = er.decide_engine(door, request_overrides=None, settings_seed={"engine": "v2"}, system={})
        assert d.is_v2 and d.source == "settings", door


def test_request_beats_user_pin(er):
    d = er.decide_engine(
        "sheet", request_overrides={"engine": "legacy"}, settings_seed={"engine": "legacy"},
        system={"default_engine": "v2"},
    )
    assert d.engine == "legacy" and d.source == "request"
    # settings_seed is the MERGE (request wins inside it), so a request
    # 'v2' over a user 'legacy' arrives as seed 'v2' — still the request.
    d = er.decide_engine(
        "sheet", request_overrides={"engine": "v2"}, settings_seed={"engine": "v2"}, system={}
    )
    assert d.is_v2 and d.source == "request"


# ── doors with no v2 lane ────────────────────────────────────────────


@pytest.mark.parametrize("door", ["folder", "mirror"])
def test_explicit_request_v2_on_a_door_without_a_lane_is_refused(er, door):
    with pytest.raises(er.EngineUnavailable) as exc_info:
        er.decide_engine(
            door, request_overrides={"engine": "v2"}, settings_seed={"engine": "v2"}, system={}
        )
    exc = exc_info.value
    assert exc.door == door and exc.engine == "v2"
    assert exc.reason == er.DOOR_V2_SUPPORT[door][1]
    assert "settings.engine" in str(exc) and exc.reason in str(exc)


@pytest.mark.parametrize("door", ["folder", "mirror"])
def test_user_pin_v2_on_a_door_without_a_lane_is_normalised_not_refused(er, door, caplog):
    """The person did not ask for v2 on THIS upload; a stale pin must not
    block them, and must not flag the row v2 either."""
    d = er.decide_engine(door, request_overrides=None, settings_seed={"engine": "v2"}, system={})
    assert d.engine == "legacy" and d.source == "door"
    seed = er.apply_engine_decision({"engine": "v2", "topic_mode": "top_down"}, d)
    assert seed == {"engine": "legacy", "topic_mode": "top_down"}


def test_unregistered_door_refuses_an_explicit_v2(er):
    with pytest.raises(er.EngineUnavailable):
        er.decide_engine("no-such-door", request_overrides={"engine": "v2"}, system={})
    assert er.decide_engine("no-such-door", system={"default_engine": "v2"}).engine == "legacy"


# ── author chunking on live URL sources ──────────────────────────────


def test_author_chunking_refuses_an_explicit_v2_request_on_live_url(er):
    with pytest.raises(er.EngineUnavailable) as exc_info:
        er.decide_engine(
            "live-url",
            request_overrides={"engine": "v2", "code_chunking_method": "author"},
            settings_seed={"engine": "v2", "code_chunking_method": "author"},
            system={},
        )
    assert "author" in str(exc_info.value)


def test_author_chunking_normalises_a_user_pin_on_live_url(er):
    d = er.decide_engine(
        "live-url",
        request_overrides={"code_chunking_method": "author"},
        settings_seed={"engine": "v2", "code_chunking_method": "author"},
        system={},
    )
    assert d.engine == "legacy" and d.source == "door" and "author" in d.note


def test_author_chunking_on_legacy_is_untouched(er):
    d = er.decide_engine(
        "live-url",
        request_overrides={"code_chunking_method": "author"},
        settings_seed={"code_chunking_method": "author"},
        system={"default_engine": "v2"},
    )
    # The default would not have moved live-url anyway; the note names the
    # door's general gap, not author chunking specifically.
    assert d.engine == "legacy" and d.source == "door"


# ── apply_engine_decision ────────────────────────────────────────────


def test_apply_legacy_decision_leaves_a_seed_without_engine_untouched(er):
    d = er.decide_engine("sheet", system={"default_engine": "legacy"})
    assert d.engine == "legacy"
    assert er.apply_engine_decision(None, d) is None
    seed = {"topic_mode": "bottom_up"}
    out = er.apply_engine_decision(seed, d)
    assert out is seed and "engine" not in out


def test_apply_v2_decision_stamps_the_seed(er):
    d = er.decide_engine("sheet", system={"default_engine": "v2"})
    assert er.apply_engine_decision(None, d) == {"engine": "v2"}
    out = er.apply_engine_decision({"topic_mode": "top_down"}, d)
    assert out == {"topic_mode": "top_down", "engine": "v2"}


def test_apply_explicit_legacy_keeps_the_key_as_legacy(er):
    d = er.decide_engine("sheet", request_overrides={"engine": "legacy"}, settings_seed={"engine": "legacy"}, system={})
    assert er.apply_engine_decision({"engine": "legacy"}, d) == {"engine": "legacy"}


def test_describe_decision_names_the_tier(er):
    assert "request tier" in er.describe_decision(
        er.decide_engine("sheet", request_overrides={"engine": "v2"}, system={})
    )
    assert "builtin tier" in er.describe_decision(er.decide_engine("sheet", system={}))

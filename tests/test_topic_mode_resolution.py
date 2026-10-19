"""`resolve_topic_modes` — the v2 scheduler's topic-producer choice follows
the legacy pipeline's precedence (ADR-078 follow-up): the dataset's own
``topic_methods`` / ``topic_mode`` first, then the admin AI Settings, then
the ``TOPIC_MODE`` environment variable, then top-down."""

import importlib

import pytest

pytest.importorskip("sqlalchemy")


class _Mods:
    """The live module objects, resolved at RUN time: other suites in the
    same process evict and re-import ``shared.*``, so a reference taken at
    collection time can be a stale copy the resolver no longer reads."""

    @property
    def engine(self):
        return importlib.import_module("shared.ingest.engine")

    @property
    def ai(self):
        return importlib.import_module("shared.ai_client.settings")


mods = _Mods()


@pytest.fixture(autouse=True)
def _no_env_topic_mode(monkeypatch):
    monkeypatch.delenv("TOPIC_MODE", raising=False)
    yield


def _settings(monkeypatch, methods):
    monkeypatch.setattr(mods.ai, "get_topic_methods", lambda: methods)


def test_dataset_topic_methods_win_over_everything(monkeypatch):
    _settings(monkeypatch, ["top_down"])
    monkeypatch.setenv("TOPIC_MODE", "top_down")
    assert mods.engine.resolve_topic_modes({"topic_methods": ["bottom_up"]}) == ("bottom_up",)


def test_dataset_single_topic_mode_wins(monkeypatch):
    _settings(monkeypatch, ["top_down"])
    assert mods.engine.resolve_topic_modes({"topic_mode": "bottom_up"}) == ("bottom_up",)


def test_empty_dataset_list_falls_through_to_ai_settings(monkeypatch):
    _settings(monkeypatch, ["bottom_up"])
    assert mods.engine.resolve_topic_modes({"topic_methods": []}) == ("bottom_up",)
    assert mods.engine.resolve_topic_modes({}) == ("bottom_up",)
    assert mods.engine.resolve_topic_modes(None) == ("bottom_up",)


def test_ai_settings_default_is_top_down_not_bottom_up(monkeypatch):
    """The regression: an admin who never touched the topic setting must get
    top-down on v2, exactly as on legacy — never the per-row producer."""
    monkeypatch.setattr(mods.ai, "get_system_settings", lambda: {})
    assert mods.engine.resolve_topic_modes({}) == ("top_down",)


def test_env_is_read_when_ai_settings_are_unavailable(monkeypatch):
    def _boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(mods.ai, "get_topic_methods", _boom)
    monkeypatch.setenv("TOPIC_MODE", "bottom_up")
    assert mods.engine.resolve_topic_modes({}) == ("bottom_up",)
    monkeypatch.delenv("TOPIC_MODE")
    assert mods.engine.resolve_topic_modes({}) == ("top_down",)


def test_both_modes_in_stable_order_and_unknown_values_ignored(monkeypatch):
    _settings(monkeypatch, ["top_down", "bottom_up"])
    assert mods.engine.resolve_topic_modes({}) == ("bottom_up", "top_down")
    assert mods.engine.resolve_topic_modes(
        {"topic_methods": ["top_down", "bottom_up", "sideways"]}
    ) == ("bottom_up", "top_down")
    assert mods.engine.resolve_topic_modes({"topic_mode": "sideways"}) == ("top_down",)

"""`resolve_topic_modes` — the v2 scheduler's topic-producer choice follows
the legacy pipeline's precedence (ADR-078 follow-up): the dataset's own
``topic_methods`` / ``topic_mode`` first, then the admin AI Settings, then
the ``TOPIC_MODE`` environment variable, then top-down."""

import pytest

pytest.importorskip("sqlalchemy")

from shared.ingest import engine as ingest_engine  # noqa: E402
import shared.ai_client.settings as ai_settings  # noqa: E402


@pytest.fixture(autouse=True)
def _no_env_topic_mode(monkeypatch):
    monkeypatch.delenv("TOPIC_MODE", raising=False)
    yield


def _settings(monkeypatch, methods):
    monkeypatch.setattr(ai_settings, "get_topic_methods", lambda: methods)


def test_dataset_topic_methods_win_over_everything(monkeypatch):
    _settings(monkeypatch, ["top_down"])
    monkeypatch.setenv("TOPIC_MODE", "top_down")
    assert ingest_engine.resolve_topic_modes(
        {"topic_methods": ["bottom_up"]}
    ) == ("bottom_up",)


def test_dataset_single_topic_mode_wins(monkeypatch):
    _settings(monkeypatch, ["top_down"])
    assert ingest_engine.resolve_topic_modes({"topic_mode": "bottom_up"}) == ("bottom_up",)


def test_empty_dataset_list_falls_through_to_ai_settings(monkeypatch):
    _settings(monkeypatch, ["bottom_up"])
    assert ingest_engine.resolve_topic_modes({"topic_methods": []}) == ("bottom_up",)
    assert ingest_engine.resolve_topic_modes({}) == ("bottom_up",)
    assert ingest_engine.resolve_topic_modes(None) == ("bottom_up",)


def test_ai_settings_default_is_top_down_not_bottom_up(monkeypatch):
    """The regression: an admin who never touched the topic setting must get
    top-down on v2, exactly as on legacy — never the per-row producer."""
    monkeypatch.setattr(ai_settings, "get_system_settings", lambda: {})
    monkeypatch.setattr(ai_settings, "get_topic_methods", ai_settings.get_topic_methods)
    assert ingest_engine.resolve_topic_modes({}) == ("top_down",)


def test_env_is_read_when_ai_settings_are_unavailable(monkeypatch):
    def _boom():
        raise RuntimeError("no database")

    monkeypatch.setattr(ai_settings, "get_topic_methods", _boom)
    monkeypatch.setenv("TOPIC_MODE", "bottom_up")
    assert ingest_engine.resolve_topic_modes({}) == ("bottom_up",)
    monkeypatch.delenv("TOPIC_MODE")
    assert ingest_engine.resolve_topic_modes({}) == ("top_down",)


def test_both_modes_in_stable_order_and_unknown_values_ignored(monkeypatch):
    _settings(monkeypatch, ["top_down", "bottom_up"])
    assert ingest_engine.resolve_topic_modes({}) == ("bottom_up", "top_down")
    assert ingest_engine.resolve_topic_modes(
        {"topic_methods": ["top_down", "bottom_up", "sideways"]}
    ) == ("bottom_up", "top_down")
    assert ingest_engine.resolve_topic_modes({"topic_mode": "sideways"}) == ("top_down",)

"""The v2 analysis plane's one chat seam, ``topics_bottom_up._chat_json``,
driven for real against a fake provider (the labelling / extraction /
canonicalisation functions around it are monkeypatched in every other
suite, so a broken import inside it used to pass CI while every v2 LLM
call on a deployment failed over to its fallback — cluster labels became
item titles)."""

import importlib

import pytest

pytest.importorskip("sqlalchemy")


class _FakeChat:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def chat_completion(self, model, messages, **kwargs):
        self.calls.append({"model": model, "messages": messages, **kwargs})
        return self.reply


def _wire(monkeypatch, reply, model="fake-chat-model"):
    factory = importlib.import_module("shared.ai_client.factory")
    settings = importlib.import_module("shared.ai_client.settings")
    fake = _FakeChat(reply)
    monkeypatch.setattr(factory, "get_chat_client", lambda: fake)
    monkeypatch.setattr(settings, "get_chat_model", lambda: model)
    return fake


def test_chat_json_calls_the_deployment_chat_model_and_parses_json(monkeypatch):
    bu = importlib.import_module("shared.analysis.topics_bottom_up")
    fake = _wire(monkeypatch, 'Sure! ```json\n{"label": "space hardware"}\n```')
    assert bu._chat_json("label these") == {"label": "space hardware"}
    assert fake.calls and fake.calls[0]["model"] == "fake-chat-model"
    assert fake.calls[0]["temperature"] == 0
    assert fake.calls[0]["messages"] == [{"role": "user", "content": "label these"}]


def test_top_down_label_comes_from_the_model_not_the_first_title(monkeypatch):
    td = importlib.import_module("shared.analysis.topics_top_down")
    _wire(monkeypatch, '{"label": "Rockets And Probes"}')
    samples = [{"title": "Orbit", "text": "satellites"}, {"title": "Lander", "text": "rockets"}]
    assert td._llm_label_cluster(samples) == "rockets and probes"


def test_bottom_up_extraction_returns_the_models_topics(monkeypatch):
    bu = importlib.import_module("shared.analysis.topics_bottom_up")
    _wire(monkeypatch, '["Carbon Capture", "urban design", ""]')
    assert bu._llm_extract_topics("t", "c") == ["carbon capture", "urban design"]


def test_tree_label_comes_from_the_model(monkeypatch):
    tree = importlib.import_module("shared.analysis.topics_tree")
    _wire(monkeypatch, '{"label": "food"}')
    assert tree._llm_label_group(["bread", "soup"]) == "food"


def test_fallbacks_still_apply_when_the_provider_fails(monkeypatch):
    td = importlib.import_module("shared.analysis.topics_top_down")
    factory = importlib.import_module("shared.ai_client.factory")

    def _boom():
        raise RuntimeError("provider down")

    monkeypatch.setattr(factory, "get_chat_client", _boom)
    assert td._llm_label_cluster([{"title": "Orbit", "text": ""}]) == "Orbit"

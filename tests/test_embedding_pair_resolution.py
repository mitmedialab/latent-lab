"""The embedding provider/model PAIR resolver (shared/ai_client/settings.py
``resolve_embedding_space``) — the one decision every ingest door and both
engines share.

Pins the bug this replaced: the v2 engine used to resolve
``embedding_provider`` and ``embedding_model`` key by key across tiers, so
a user's AI Settings pinning ``embedding_provider=cohere`` (with the model
left blank) was paired with the deployment's ``text-embedding-3-small`` and
every embed job failed with "Cohere embed error: 404 ... model
'text-embedding-3-small' not found" — while ordinary CSV uploads on the
legacy engine, which ignores the per-user keys, kept working.

Modules are resolved at TEST time (``S`` fixture / importlib inside tests),
never at collection: other test modules replace the ``shared`` tree in
sys.modules, and a module object captured at import would no longer be the
one the lazy imports inside spaces.py / steps.py reach (its monkeypatches
would be invisible and its exception classes distinct).
"""

from __future__ import annotations

import importlib
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

OPENAI_MODEL = "text-embedding-3-small"


@pytest.fixture()
def S():
    return importlib.import_module("shared.ai_client.settings")


@pytest.fixture()
def deployment(monkeypatch, S):
    """A deployment with OpenAI + Cohere keys, EMBEDDING_MODEL from env, and
    a system_settings row the test controls (no DB)."""
    state = {"system": {}}
    for var in ("AI_PROVIDER", "EMBEDDING_PROVIDER", "CHAT_PROVIDER", "OLLAMA_BASE_URL",
                "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_BASE_URL", "HUGGINGFACE_API_TOKEN", "HF_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    monkeypatch.setenv("EMBEDDING_MODEL", OPENAI_MODEL)
    monkeypatch.setattr(S, "get_system_settings", lambda: dict(state["system"]))
    return state


def test_nothing_pinned_takes_the_deployment_pair(deployment, S):
    assert S.resolve_embedding_space({}) == ("openai", OPENAI_MODEL)
    deployment["system"] = {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
    assert S.resolve_embedding_space({}) == ("cohere", "embed-v4.0")
    assert S.resolve_embedding_space(None) == ("cohere", "embed-v4.0")


def test_the_observed_bug_a_user_provider_never_borrows_another_providers_model(deployment, S):
    # The exact production state: the user's AI Settings pinned Cohere and
    # the modal saved the blanked model; the deployment's model is OpenAI's.
    with pytest.raises(S.EmbeddingConfigError) as exc:
        S.resolve_embedding_space(
            {"embedding_provider": "cohere", "embedding_model": ""},
            origin="your AI Settings",
        )
    msg = str(exc.value)
    assert "embedding_provider 'cohere' is pinned in your AI Settings" in msg
    assert "no cohere embedding model is configured" in msg
    assert f"'{OPENAI_MODEL}' is a openai/azure-openai model" in msg
    assert "Pick a cohere model in AI Settings" in msg
    # A missing key behaves like a blank one.
    with pytest.raises(S.EmbeddingConfigError):
        S.resolve_embedding_space({"embedding_provider": "cohere"})


def test_a_pinned_provider_takes_the_deployment_model_only_when_it_belongs_to_it(deployment, S):
    deployment["system"] = {"embedding_model": "embed-v4.0"}
    assert S.resolve_embedding_space({"embedding_provider": "cohere"}) == ("cohere", "embed-v4.0")
    assert S.resolve_embedding_space({"embedding_provider": " Cohere "}) == ("cohere", "embed-v4.0")


def test_a_pinned_model_infers_its_provider_when_credentials_exist(deployment, S, monkeypatch):
    deployment["system"] = {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
    # An OpenAI model in the user tier runs on OpenAI (its key is present),
    # not on the deployment's Cohere provider.
    assert S.resolve_embedding_space({"embedding_model": OPENAI_MODEL}) == ("openai", OPENAI_MODEL)
    # Without credentials for the inferred provider the deployment provider
    # is tried and the pair is refused rather than sent to the wrong API.
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(S.EmbeddingConfigError) as exc:
        S.resolve_embedding_space({"embedding_model": OPENAI_MODEL})
    assert "cannot run on the 'cohere' provider" in str(exc.value)
    # An Ollama model name resolves to Ollama once a base URL exists.
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434")
    assert S.resolve_embedding_space({"embedding_model": "nomic-embed-text"}) == ("ollama", "nomic-embed-text")


def test_a_complete_pair_wins_but_is_still_validated(deployment, S):
    assert S.resolve_embedding_space(
        {"embedding_provider": "cohere", "embedding_model": "embed-multilingual-v3.0"}
    ) == ("cohere", "embed-multilingual-v3.0")
    # Unknown model names (custom Ollama tags, HF repos) are trusted.
    assert S.resolve_embedding_space(
        {"embedding_provider": "huggingface", "embedding_model": "Qwen/Qwen3-Embedding-8B"}
    ) == ("huggingface", "Qwen/Qwen3-Embedding-8B")
    with pytest.raises(S.EmbeddingConfigError) as exc:
        S.resolve_embedding_space(
            {"embedding_provider": "cohere", "embedding_model": OPENAI_MODEL}, origin="dataset 7's settings"
        )
    assert "(resolved from dataset 7's settings)" in str(exc.value)


def test_a_broken_deployment_pair_fails_the_same_way_for_every_door(deployment, S):
    # system_settings pins Cohere, the model falls to EMBEDDING_MODEL (OpenAI).
    deployment["system"] = {"embedding_provider": "cohere"}
    with pytest.raises(S.EmbeddingConfigError) as exc:
        S.resolve_embedding_space({})
    assert "cannot run on the 'cohere' provider" in str(exc.value)
    assert "resolved from the deployment settings" in str(exc.value)
    # The global getters are unchanged (they still describe the raw config;
    # provider_model_warnings flags it on the settings page).
    assert S.get_embedding_provider() == "cohere"
    assert S.get_embedding_model_name() == OPENAI_MODEL
    assert any("Every dataset created while this stands" in w for w in S.provider_model_warnings())


def test_missing_model_and_missing_provider_are_named(deployment, S, monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "")
    with pytest.raises(S.EmbeddingConfigError) as exc:
        S.resolve_embedding_space({})
    assert "no embedding model is configured for provider 'openai'" in str(exc.value)


def test_explicit_system_dict_lets_a_patch_validate_before_storing(deployment, S):
    # PATCH /system-settings validates the merged row it is about to store,
    # independent of the cached one.
    assert S.resolve_embedding_space({}, system={"embedding_provider": "openai"}) == ("openai", OPENAI_MODEL)
    with pytest.raises(S.EmbeddingConfigError):
        S.resolve_embedding_space({}, system={"embedding_provider": "cohere"})
    assert S.resolve_embedding_space(
        {}, system={"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
    ) == ("cohere", "embed-v4.0")


def test_embedding_pair_problem_table(S):
    assert S.embedding_pair_problem("cohere", OPENAI_MODEL)
    assert S.embedding_pair_problem("openai", "embed-v4.0")
    assert S.embedding_pair_problem("openai", "nomic-embed-text")
    assert S.embedding_pair_problem("azure-openai", OPENAI_MODEL) is None
    assert S.embedding_pair_problem("ollama", "my-custom-tag:latest") is None
    assert S.embedding_pair_problem("", OPENAI_MODEL) is None
    assert S.embedding_pair_problem("cohere", None) is None


def test_stamp_embedding_pair_records_the_decision_on_the_seed(deployment, S):
    stamp_embedding_pair = importlib.import_module("shared.ingest.spaces").stamp_embedding_pair
    seed = {"engine": "v2", "topic_mode": "top_down"}
    assert stamp_embedding_pair(seed) == ("openai", OPENAI_MODEL)
    assert seed == {
        "engine": "v2", "topic_mode": "top_down",
        "embedding_provider": "openai", "embedding_model": OPENAI_MODEL,
    }
    bad = {"embedding_provider": "cohere", "embedding_model": ""}
    with pytest.raises(S.EmbeddingConfigError):
        stamp_embedding_pair(bad, origin="your AI Settings")
    assert bad == {"embedding_provider": "cohere", "embedding_model": ""}  # untouched on failure


def test_pipeline_snapshot_records_the_pair_not_half_of_it(deployment, S):
    # get_pipeline_settings is the system tier of effective settings AND the
    # legacy processor's snapshot into dataset.settings: a model without its
    # provider is what let the AI Settings modal show "OpenAI" selected on a
    # Cohere deployment, and a legacy dataset record half a pair.
    snap = S.get_pipeline_settings()
    assert (snap["embedding_provider"], snap["embedding_model"]) == ("openai", OPENAI_MODEL)
    deployment["system"] = {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
    snap = S.get_pipeline_settings()
    assert (snap["embedding_provider"], snap["embedding_model"]) == ("cohere", "embed-v4.0")


def test_v2_embed_client_gets_the_ai_settings_key_like_the_legacy_engine(deployment, S, monkeypatch):
    """The v2 embed step used to build its provider through create_ai_client
    (env keys only, AI_PROVIDER mutated in os.environ); a Cohere key entered
    only in AI Settings worked for legacy datasets and failed v2 ones."""
    F = importlib.import_module("shared.ai_client.factory")
    _embed_texts = importlib.import_module("shared.ingest.steps")._embed_texts

    deployment["system"] = {"cohere_api_key": "co-from-ai-settings"}
    monkeypatch.delenv("COHERE_API_KEY")
    seen = {}

    class _Client:
        def embedding(self, input, model):
            seen["model"] = model
            return [[0.0, 1.0] for _ in input]

    def _fake_create(provider_name, api_key=None):
        seen["provider"] = provider_name
        seen["key"] = api_key
        return _Client()

    monkeypatch.setattr(F, "_create_provider_for", _fake_create)
    space = SimpleNamespace(provider="cohere", model="embed-v4.0")
    assert _embed_texts(space, ["a", "b"]) == [[0.0, 1.0], [0.0, 1.0]]
    assert seen == {"provider": "cohere", "key": "co-from-ai-settings", "model": "embed-v4.0"}
    assert "AI_PROVIDER" not in os.environ  # never mutated as a side channel
    # Same key resolution the deployment-wide client uses.
    monkeypatch.setattr(S, "get_embedding_provider", lambda: "cohere")
    F.get_embedding_client()
    assert seen["key"] == "co-from-ai-settings"

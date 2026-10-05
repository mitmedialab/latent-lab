# ADR-049: Curated Chat-Model Selection

## Status
Accepted

## Date
2026-04-24

## Context

The pipeline leans on chat models in four places (topic extraction bottom-up,
topic labeling top-down, date-format inference, and caption enrichment),
plus a handful of app-server endpoints (search/idea summarisation, chat over
a dataset, field suggestions). All of them go through
`shared.ai_client.get_chat_completion_response(model=get_chat_model(), ...)`,
and `get_chat_model()` already resolves from the DB-backed `system_settings`
row before falling back to the `CHAT_MODEL` env var (see ADR-008).

ADR-008 delivered provider-level flexibility; `AISettingsModal` even has a
chat-provider + chat-model picker. But in practice the picker had two dead
ends that made the feature unusable for end users:

1. **Ollama dropdown is empty until the user pulls a model.** `GET
   /ollama/models` lists only what Ollama already has on disk. A first-time
   user sees "No models available" and has to know Ollama's CLI to make
   progress.
2. **No discoverability for recommended models.** There was no answer to
   "what should I pick?" other than reading env templates.

Product asked us to pick **four canonical chat models** and make them
first-class in the UI:

- **Llama 3.1 8B** (open-source, local)
- **Gemma 3 1B** (open-source, local, laptop-friendly)
- **GPT-4o mini** (hosted, best quality, needs an API key)
- **Mistral 7B** (open-source, local, punchy at labeling)

The ask also required exploring HuggingFace. Ollama already accepts
HuggingFace GGUF repos via the `hf.co/<user>/<repo>` pull syntax, so a
dedicated HuggingFace provider is not required for this ADR — see
`docs/chat-models.md` for the user-facing recipe.

## Decision

### 1. Single source of truth: `shared/ai_client/model_catalog.py`

A frozen `ChatModelEntry` dataclass encodes each curated model with:

- stable `id`, `display_name`, `family`, `size`
- `primary_provider` + ordered `fallback_providers`
- provider-specific names (`ollama_name`, `openai_name`,
  `azure_deployment_hint`)
- `hf_reference` — the HuggingFace card for attribution and so the Ollama
  pull path can be documented consistently
- human-readable `description`

The module exposes `get_catalog()`, `get_entry(id)`,
`find_entry_for_model_name(provider, name)`, `catalog_as_dicts()`, and
`ollama_models_to_preload()`. The backend serialises the catalog for the UI
and the Ollama startup script reads `ollama_models_to_preload()` (indirectly,
via the `OLLAMA_CHAT_MODELS` env var) to pre-pull every recommended local
model on container start.

### 2. Ollama-first, hosted fallback

The three open-source models (Llama, Gemma, Mistral) list `primary_provider
= "ollama"` with no hosted fallback. This matches the product ask
("prioritise Ollama first") and keeps self-hosters off the critical path of
an OpenAI outage. GPT-4o mini keeps `openai` primary with `azure-openai` as
the fallback since the same model name is served from both. We chose this
over adding a hosted Llama/Mistral route (OpenRouter, Fireworks, Together,
etc.) because none of those providers are wired into the factory today and
the scope of this ADR is the four requested models, not a new provider.

### 3. Extend (don't replace) the existing resolution path

No changes to `get_chat_model()`, `get_chat_client()`, or any call site.
Because the catalog only drives the UI and startup side, every call site
that already went through those resolvers (tracked in
`test_chat_model_dispatch.py::TestCallSitesUseDynamicModel`) picks up the
user's new choice the next time the 30-second settings cache flips.

### 4. Two new backend endpoints

- **`GET /chat-models/catalog`** — returns the catalog plus two
  installation signals: `ollama_available` (is Ollama reachable at all?)
  and `installed_ollama_tags` (which recommended tags are already pulled).
  The UI uses these to render "(not installed — click Pull below)" next to
  un-pulled options.
- **`POST /ollama/pull`** — proxies to Ollama's `/api/pull` with
  `stream=false` and a 30-minute timeout. Accepts any Ollama-resolvable tag,
  including `hf.co/<user>/<repo>` for HuggingFace GGUF weights.

### 5. UI changes in `AISettingsModal`

- Fetches the catalog on mount.
- The chat-model dropdown merges catalog recommendations with
  `GET /ollama/models` output (when Ollama is the selected provider) and
  with `OPENAI_CHAT_MODELS` (for OpenAI / Azure). Recommended-but-not-yet-
  installed Ollama models appear in the list with a
  "(not installed — click Pull below)" hint.
- A "Pull `<tag>`" button appears when the selected chat model is a catalog
  Ollama entry that isn't installed. Clicking it POSTs to `/ollama/pull`,
  then re-fetches both the Ollama tag list and the catalog (so the hint
  clears without a reload).
- A friendly message surfaces when Ollama is unreachable
  ("Ollama is not reachable at the configured OLLAMA_BASE_URL…").

### 6. Ollama container pre-pulls the curated set

`ollama/startup.sh` gained:

- `OLLAMA_CHAT_MODELS` env var (default `"llama3.1:8b gemma3:1b mistral:7b"`)
  — the set pulled on boot.
- `PULL_CURATED_CHAT_MODELS=true|false` kill switch for CI / smoke tests
  where disk and bandwidth matter.
- `pull_if_missing` helper that pulls each tag only if it's not already on
  disk. Failures for curated models log a warning but do not abort startup,
  since the user can still pick a different model from the dropdown.

The hard-failing behaviour for the active `CHAT_MODEL` and `EMBEDDING_MODEL`
is preserved — if the model the app is actively configured to use can't be
pulled, the container exits.

### 7. HuggingFace support — via Ollama, not a new provider

Ollama already supports pulling HuggingFace GGUF weights with
`ollama pull hf.co/<user>/<repo>`. The same tag works with `POST
/ollama/pull`, so users who want a model we didn't pre-curate can paste a
HuggingFace reference into a future "custom model" field and the rest of
the stack works unchanged. Adding a dedicated HuggingFace Inference
Endpoints provider would require a new `BaseAIProvider` subclass,
rate-limit config, and UI wiring — scope we're punting to a follow-up if
there's demand for hosted HF endpoints specifically.

## Consequences

- First-time Ollama users see the recommended lineup (Llama 3.1 8B, Gemma 3
  1B, Mistral 7B) without touching a terminal.
- GPT-4o mini remains the default for hosted deployments — no change to
  `env.dev.template` CHAT_MODEL default.
- Container startup takes longer the first time on fresh volumes (three
  extra `ollama pull` calls, ~7 GB combined). Disable with
  `PULL_CURATED_CHAT_MODELS=false` where that matters.
- Embeddings are untouched. The catalog is **chat-only**; embedding
  providers and models remain configured independently via
  `embedding_provider` / `embedding_model` in `system_settings`
  (ADR-047 for Cohere multimodal).
- Adding a fifth model requires one entry in `model_catalog.py` plus a
  matching line in the test catalog-expectations set.

## Testing

- `tests/test_chat_model_catalog.py` — the catalog contains the four
  requested models, the Ollama tags are exactly right, GPT-4o mini is
  hosted-only, the preload list matches, serialisation is JSON-safe.
- `tests/test_chat_model_dispatch.py` — `get_chat_model()` /
  `get_chat_provider()` / `get_api_key_for_provider()` resolve DB first then
  env; `_create_provider_for(provider)` dispatches to every provider
  including case-insensitive; every call site listed in
  `CALL_SITES` still goes through `get_chat_model` or `get_chat_client`
  so switching models in AI Settings actually propagates.
- Existing `tests/test_embedding_*` and `tests/test_cohere_provider.py`
  continue to pass unchanged — embedding routing is untouched.

## References

- ADR-008 — AI Provider Abstraction
- ADR-030 — Pipeline Checkpointing
- ADR-046 — HDBSCAN Top-Down Topics
- ADR-047 — Cohere Multimodal Embeddings
- ADR-048 — Multi-Embedding-Model Selection + HuggingFace Provider
- `docs/chat-models.md` — user-facing guide (model picker + HuggingFace)

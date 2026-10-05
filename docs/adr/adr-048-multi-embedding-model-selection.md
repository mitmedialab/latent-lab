# ADR-048: Multi-Embedding-Model Selection + HuggingFace Provider

- **Status:** Accepted
- **Date:** 2026-04-24
- **Supersedes:** n/a (extends ADR-008 AI provider abstraction and
  ADR-047 Cohere multimodal embeddings)

## Context

LatentLab initially exposed a single embedding model per installation
(`nomic-embed-text` for local Ollama, `text-embedding-ada-002` for OpenAI,
`embed-v4.0` for Cohere, `gemini-embedding-2-preview` for Gemini). Users
had no UI to switch between them and no guidance on which MTEB-leader
model was best for their workload.

Concrete ask: support the following six models and let users pick between
them in the AI Settings modal:

1. Nomic Embed Text (local, 768-dim, already shipping)
2. all-MiniLM (small, 384-dim)
3. OpenAI `text-embedding-3-large` (hosted, 3072-dim)
4. F2LLM-v2 14B — MTEB **clustering** leader (2026-04)
5. Qwen3 Embedding 8B — MTEB **pair classification** leader (2026-04)
6. Octen Embeddings 8B — MTEB **STS** leader (2026-04)

Constraints:

- Prefer Ollama when the model is local-capable — we already ship an
  embedded Ollama in the Electron bundle and Docker dev stack.
- Don't paper over a user's deployment constraints: 8 B / 14 B embedders
  need a GPU or a managed endpoint; surface that in the UI rather than
  failing silently.
- Don't break existing behaviour for OpenAI / Azure / Cohere / Gemini
  users.
- Keep vector-space switches safe: a model swap means existing datasets
  need to be re-embedded to search against new queries.

## Decision

### 1. Curated registry as source of truth

Introduce
[`shared/ai_client/embedding_registry.py`](../../shared/ai_client/embedding_registry.py).
Each `EmbeddingModelSpec` carries:

- stable `id`, user-facing `display_name`, `description`, `mteb_note`,
  `install_hint`
- `primary_provider` and ordered `fallbacks` list
- `provider_models`: a mapping from provider id → the exact model string
  that provider expects (e.g. Ollama tag vs. HF repo id)
- `dimensions`, `context_length` — metadata the UI uses for warnings

The registry is **hand-curated**, not discovered dynamically from Ollama /
HuggingFace. We want to guarantee the listed models have been tested by
the maintainers; users can still type in arbitrary model names manually.

### 2. HuggingFace as a new provider

Add `shared/ai_client/providers/huggingface_provider.py`. It implements
the `BaseAIProvider` embedding interface and:

- defaults to the serverless Inference API
  (`https://api-inference.huggingface.co/pipeline/feature-extraction/{model}`);
- accepts `HUGGINGFACE_ENDPOINT_URL` for dedicated endpoints (the only path
  that hosts 8 B / 14 B embedders);
- normalises the two response shapes HF returns (sentence-level vs.
  token-level per-model) with mean pooling;
- raises `NotImplementedError` for chat — HF is an embedding-only provider
  in this integration, mirroring how Cohere is wired.

Rate limits default to 300 req/min (HF Pro tier) and are overridable via
`HUGGINGFACE_MAX_REQUESTS_PER_MINUTE` / `HUGGINGFACE_MAX_CONCURRENT_REQUESTS`.

### 3. Ollama-first resolver

`resolve_provider_and_model(model_id, available_providers)` walks
`[primary_provider, *fallbacks]` and picks the first provider the user has
credentials for. Intentional: if both Ollama and HuggingFace are
configured, Nomic / Qwen3 go to Ollama (local, free) and F2LLM / Octen go
to HuggingFace (local copy doesn't exist).

### 4. New `/embedding-models` endpoint

[`app_server/main.py`](../../app_server/main.py) now exposes
`GET /embedding-models` returning the full registry **plus** the list of
providers the backend has credentials for. The client uses that second
field to grey-out models whose only provider is unconfigured — so the UI
can show a gentle "you need to add an HF token" instead of a runtime
failure.

### 5. AISettingsModal

`client/src/components/AISettingsModal/index.tsx` now:

- adds a **HuggingFace** button to the embedding provider row;
- fetches `/embedding-models` once on mount and uses it to populate the
  model dropdown (with provider-specific model strings);
- surfaces per-model metadata (description, dim, MTEB note, install hint)
  below the dropdown;
- warns when the currently-selected provider is missing credentials;
- carries a new `huggingface_api_token` + `huggingface_endpoint_url`
  field pair wired through the `system-settings` PATCH flow.

### 6. Settings + env detection

`shared/ai_client/settings.py::detect_default_provider` now picks up
`HUGGINGFACE_API_TOKEN` / `HF_TOKEN` as an additional fallback **after**
Ollama. Rationale: HF is hosted / paid, Ollama is local / free. If
someone has both, keep the existing preference for local inference.

`get_api_key_for_provider("huggingface")` reads the token from
`system_settings.huggingface_api_token` first, then env vars.

`validate_pipeline_settings` now blocks vision-embedding mode when the
embedding provider is `huggingface` (same rule as OpenAI / Azure — no
paired image encoder in this integration).

## Consequences

### Good

- Users can pick the best embedder for their workload (clustering vs.
  pair classification vs. STS) without editing env files or redeploying.
- Existing behaviour is fully preserved: the registry entry
  `openai-text-embedding-3-large` routes to the unchanged OpenAI provider,
  Cohere / Gemini routing is untouched, and the legacy auto-detection
  still defaults to OpenAI when nothing is configured.
- The curated list doubles as product guidance — when we add new MTEB
  leaders we update one file and the UI / docs / tests all pull from it.

### Tradeoffs

- The 8 B / 14 B embedders really do need serious hardware. We surface
  this in `install_hint` and in the docs but cannot remove the
  prerequisite.
- Switching embedders silently invalidates previously-computed vectors in
  existing datasets. The modal warns on a provider-level switch but does
  **not** yet ask for re-processing. Follow-up ticket: tag datasets with
  their embedding model and warn on query-time mismatch.
- HF response shapes vary across models; the `_normalise_response` helper
  handles the two observed shapes (sentence-level, token-level) — if HF
  ever returns a third, we'll need to extend it. The unit tests lock in
  both current shapes.

### Alternatives considered

- **Sentence-transformers local** — requires bundling PyTorch + GPU drivers
  with the Electron build. Rejected for complexity; Ollama covers the
  same use case.
- **Dynamic discovery** (scrape MTEB leaderboard) — too brittle; MTEB
  scores change weekly, model names aren't stable. A curated registry
  revisable via PR is more durable.
- **Per-dataset embedding config** (choose a different model per upload)
  — deferred. The system-wide setting is a simpler mental model for
  first cut; revisit if users actually want to mix vector spaces.

## References

- [`docs/spec-embedding-models.md`](../spec-embedding-models.md) — user-
  facing catalogue and setup instructions.
- [`tests/test_embedding_registry.py`](../../tests/test_embedding_registry.py),
  [`tests/test_huggingface_provider.py`](../../tests/test_huggingface_provider.py),
  [`tests/test_embedding_routing.py`](../../tests/test_embedding_routing.py)
  — the three test files locking behaviour.
- ADR-008 — AI provider abstraction this extends.
- ADR-047 — Cohere multimodal embeddings, the most recent prior-art for a
  hosted embedding-only provider.

# ADR-047: Cohere embed-v4 for Hosted Multimodal Embeddings

## Status
Accepted

## Date
2026-04-24

## Context

Before this change LatentLab had two ways to embed images:

1. **Caption + text embed** — a VLM writes a description, then the text embedding model embeds the caption. Works with any embedding provider but loses information (the VLM is a lossy proxy for pixels).
2. **Direct vision embed (ADR-046)** — `nomic-embed-vision-v1.5` in the OCR parser service produces a 768-dim vector in the same space as `nomic-embed-text`. Works only when the embedding provider is Ollama and the parser is running natively on macOS with MPS.

Gemini Embedding 2 was the only hosted provider that could do native multimodal in a shared vector space, but it requires Vertex AI / a GCP service account and is awkward for users who just want a hosted API key.

This left a gap: **a hosted embedding option that supports “Vision Model Embed” without self-hosting Ollama and without GCP**. The UI surfaced this gap as a disabled toggle with the note *“Vision embedding requires Local (Ollama) embeddings with a paired model”*.

Cohere [`embed-v4.0`](https://docs.cohere.com/docs/multimodal-embeddings) closes it: a single hosted model that embeds text and images into the same vector space, with a simple API-key auth model and batch support (up to 96 texts / images per request, 20 MB per call).

## Decision

### 1. Add Cohere as a full `BaseAIProvider`

`shared/ai_client/providers/cohere_provider.py` implements the abstract interface from ADR-008:

- `embedding()` / `embedding_async()` — text embedding (sync + async) with `input_type` translated from the existing Gemini-style `task_type` kwarg (`RETRIEVAL_QUERY` → `search_query`, `RETRIEVAL_DOCUMENT` → `search_document`, etc.).
- `batch_embedding_async()` — text batching at the Cohere per-request cap (96).
- `multimodal_embedding_async()` / `multimodal_embedding_batch_async()` — image embedding with optional caption via Cohere's `inputs` payload (base64 data URLs).
- `supports_multimodal_embedding() → True`.
- `chat_completion*()` — raises `NotImplementedError`. Cohere's chat model is not wired in here; users must pair Cohere embeddings with a separate chat provider (OpenAI, Anthropic, Gemini, Ollama) for topic extraction.
- Response parser accepts both v1 (`embeddings: [...]`) and v2 (`embeddings: {float: [...]}`) shapes so the code is tolerant of future API shape changes.

Registered in:

- `shared/ai_client/providers/__init__.py`
- `shared/ai_client/factory.py` — `create_provider()` and `_create_provider_for()`
- `shared/ai_client/settings.py` — `detect_default_provider()` picks `cohere` when `COHERE_API_KEY` is set and no OpenAI/Azure key wins, `get_api_key_for_provider("cohere")` reads DB then env.

### 2. Generalise the multimodal dispatch path

Previously `_process_gemini_batch` was hard-coded to fire when `get_embedding_provider() == "gemini"` and only understood the `gemini_multimodal` request tag. Replaced with:

- `_process_multimodal_batch` — fires for any provider whose `supports_multimodal_embedding()` returns `True`. Prefers `provider.multimodal_embedding_batch_async(items=[...])` when available (Cohere batches up to 8 images per call) and falls back to per-item `multimodal_embedding_async()` otherwise.
- Request tag `gemini_multimodal` → generic `multimodal`. The old tag is still accepted on both the dispatch side and the read side (`create_object_identifier_to_embedding`) for backward compatibility with any in-flight jobs.
- `_process_gemini_batch` kept as a module-level alias to `_process_multimodal_batch` for callers that imported it by name.

### 3. Unblock the “Vision Model Embed” UI toggle for Cohere

`visionBlocked` in `client/src/components/AISettingsModal/index.tsx` now only blocks OpenAI + Azure (no vision pair exists for those). Cohere and Ollama are both valid targets for the toggle. `validate_pipeline_settings` in `shared/ai_client/settings.py` enforces the same rule server-side.

The UI exposes Cohere as a fourth embedding provider button with embed-v4.0 / v3 model options and a Cohere API key input. When the user selects `cohere` + `image_embedding_method=vision`, the “Vision Embedding Model” read-only display shows the selected Cohere model (default `embed-v4.0`) instead of `nomic-embed-vision-v1.5`.

### 4. System-settings plumbing

`/system-settings` GET returns a masked `cohere_api_key`. PATCH accepts `cohere_api_key` in its `ALLOWED_KEYS` set and persists it using the same masked-value-preserves-existing pattern as `openai_api_key` / `anthropic_api_key` / `azure_openai_api_key`.

### 5. `task_type=CLUSTERING` for dataset embeddings

Cohere v3+ embed models project the same input into different vectors per
`input_type`. The pairs that make sense for LatentLab are:

| Use case | `input_type` | Where it's emitted |
|---|---|---|
| Dataset object vectors (text + image) | `clustering` | `processing_server/utils/embeddings.py` request creation |
| Concept description (compared against object vectors) | `clustering` | `processing_server/jobs/concept_projection_job.py` |
| Search box, RAG retrieval, manipulation axis words | `search_query` | `app_server/main.py` (existing; unchanged) |

LatentLab is a clustering / visualisation product first — search is a
secondary feature — so dataset embeddings live in Cohere's clustering
subspace where cluster cohesion is highest. Search queries continue to
fire `RETRIEVAL_QUERY` (→ `search_query`); cosine similarity across
`search_query`-embedded queries and `clustering`-embedded documents stays
well-defined (same model, same dimensions) but is slightly less precise
than the matched `search_query` ↔ `search_document` pair. Acceptable
trade: tighter clusters for the headline UI, marginal recall@1 hit on
the search affordance.

Implementation:

- `DATASET_EMBEDDING_TASK_TYPE = "CLUSTERING"` constant in
  `processing_server/utils/embeddings.py`. Both the `text` and
  `multimodal` request rows carry it in their JSONL.
- `_process_multimodal_batch` reads `task_type` off the first request and
  forwards it to `provider.embedding_async`,
  `multimodal_embedding_async`, and `multimodal_embedding_batch_async`.
- The bulk-processor path (`shared/ai_client/models.py::_call_ai_api`
  already passes the request row's surplus fields through as kwargs, so
  Ollama / OpenAI / HuggingFace receive `task_type` and pop it.
- Gemini benefits identically — its native `task_type` accepts
  `CLUSTERING`. Other providers ignore it.

**Backwards compatibility.** Datasets processed before this change are
stored in the `search_document` subspace. They keep working unchanged;
they just don't get the clustering-subspace boost until reprocessed. No
schema change, no migration.

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `COHERE_API_KEY` | _unset_ | Cohere API key. Triggers `detect_default_provider() == "cohere"` when no OpenAI/Azure key is set. |
| `AI_PROVIDER=cohere` | _auto-detected_ | Explicit provider selection. |
| `EMBEDDING_MODEL=embed-v4.0` | _no default_ | Cohere embedding model. v4 supports text + image; v3 supports text only (and one image per call, not batched). |
| `IMAGE_EMBEDDING_METHOD=vision` | `caption` | Route images through the native multimodal endpoint instead of the caption pipeline. |

### DB Settings (overrides env)

Same keys as above under `system_settings.settings` JSON. `cohere_api_key` is stored masked (last 4 chars) in API responses.

### Per-request Batch Sizes

| Cap | Source |
|---|---|
| `COHERE_TEXT_BATCH_SIZE = 96` | Cohere's `/v2/embed` per-request text cap |
| `COHERE_IMAGE_BATCH_SIZE = 8` | Conservative to stay under the 20 MB payload cap |

## Consequences

### Positive

- First hosted option for direct-vision image embedding without Ollama or GCP.
- Text queries (search) and image items live in the same vector space, so cross-modal retrieval works out of the box.
- Generalised multimodal path means the next joint-space provider adds O(1) code: set `supports_multimodal_embedding() → True` and implement `multimodal_embedding_async`.
- Legacy `gemini_multimodal` tag still parsed — no migration required for in-flight datasets.

### Negative

- Cohere is only an **embedding** provider in this integration. Users must configure a second provider for chat / topic extraction. This is surfaced in the UI copy and env templates.
- Cohere v2 API does not accept text + image in the same input object, so a caption attached to an image item is dropped by the Cohere path (the caption already lives as its own text embedding via the parser pipeline, so search still works).
- Added dependency on Cohere's rate limits (1000 req/min configured; their production tier goes higher).

### Risks

- Cohere API shape changes. Mitigated by the response parser accepting both v1 and v2 shapes.
- Cost: embed-v4 is metered per image / per 1M tokens. Users should understand the pricing before flipping a large dataset to Cohere.

## Related ADRs

- [ADR-008](adr-008-ai-provider-abstraction.md) — the provider abstraction this extends
- [ADR-009](adr-009-jsonl-batch-ai-processing.md) — batch processing the multimodal path hooks into
- [ADR-012](adr-012-postgresql-json-embeddings.md) — same vector shape; no schema change needed
- [ADR-019](adr-019-ocr-microservice.md) — parser-vision path this sits alongside (not replaces)
- [ADR-046](adr-046-hdbscan-topdown-topics.md) — introduced the parallel `nomic-embed-vision` path

## Spec

See [docs/spec-image-embeddings.md](../spec-image-embeddings.md) for the full behavioural spec covering all four image-embedding branches (caption, parser-vision, Ollama vision model, native multimodal), the request tags they emit, and the test cases that lock each branch in place.

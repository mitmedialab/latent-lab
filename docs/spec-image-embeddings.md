# Image Embeddings — Behavioural Spec

## Purpose

This spec is the contract for how images end up as vectors in LatentLab. It covers every code path a future change could break and maps each one to the test that holds it in place.

If you're modifying anything under `processing_server/utils/embeddings.py`, `shared/ai_client/providers/`, `shared/vision_client/`, or the `AISettingsModal` image section, read this first and make sure the test suite in `tests/` still passes.

Related docs:

- [ADR-008](adr/adr-008-ai-provider-abstraction.md) — the provider abstraction
- [ADR-019](adr/adr-019-ocr-microservice.md) — parser service
- [ADR-046](adr/adr-046-hdbscan-topdown-topics.md) — parser-vision (nomic-embed-vision) path and top-down clustering
- [ADR-047](adr/adr-047-cohere-multimodal-embeddings.md) — Cohere embed-v4 hosted multimodal path
- [docs/spec-configurable-pipeline.md](spec-configurable-pipeline.md) — system-wide pipeline settings spec
- [tests/README.md](../tests/README.md) — how to run the tests that enforce this spec

## Terminology

| Term | Meaning |
|---|---|
| **Item** | One row in the converted dataset — an image, a text document, a PDF chunk, etc. |
| **Request** | A JSONL line in `embedding_requests_file` describing how to embed one item. |
| **`embedding_type`** | A tag on each request that tells the pipeline which endpoint to hit. Current values: `text`, `image`, `parser_vision`, `multimodal`, `gemini_multimodal` (legacy). |
| **Joint vector space** | A single vector space that contains both text and image vectors produced by the same model, so cosine similarity across modalities is meaningful. Guaranteed by `nomic-embed-text` + `nomic-embed-vision`, by Gemini Embedding 2, and by Cohere embed-v4. |
| **Captioned image** | An image item whose `text` field is non-empty (filled by a VLM earlier in the parser pipeline). |

## Settings That Drive Routing

Resolved from `system_settings.settings` first, then env vars.

| Setting | Values | Default | Source |
|---|---|---|---|
| `include_images` | `true` / `false` | `true` (folder), `false` (CSV) | `shared/ai_client/settings.py::get_include_images` |
| `image_embedding_method` | `caption` / `vision` | `caption` | `get_image_embedding_method` |
| `embedding_provider` | `openai` / `azure-openai` / `ollama` / `gemini` / `cohere` | auto-detected | `get_embedding_provider` |
| `embedding_model` | e.g. `embed-v4.0`, `nomic-embed-text` | provider-dependent | `get_embedding_model_name` |
| `VISION_PROVIDER` | `ollama` | `ollama` | env var only |
| `VISION_EMBEDDING_MODEL` | e.g. `nomic-embed-vision` | unset | env var only |
| `PARSER_VISION_EMBEDS` | `true` / `false` | `false` | env var only |
| `vlm_model` | e.g. `llava` | provider default | DB setting |
| `context_enriched_captions` | `true` / `false` | `true` | DB setting |

The UI (`AISettingsModal`) blocks `image_embedding_method = "vision"` when `embedding_provider ∈ {openai, azure-openai}` because neither has a paired vision embedder. `validate_pipeline_settings` enforces the same rule server-side.

## Routing Decision Tree

Implemented in `processing_server/utils/embeddings.py::create_embedding_requests_file`. Evaluated per item, in order. First match wins.

```
if precomputed_embedding_exists(item):
    # OCR parser already produced an embedding (PARSER_EMBEDS=true)
    stash embedding in _precomputed_embeddings, WRITE NOTHING

elif is_image and provider.supports_multimodal_embedding():
    # Gemini embed-2, Cohere embed-v4, …
    emit {"embedding_type": "multimodal", image_path, text, model}

elif is_image and parser_vision_available() and get_embedding_provider() == "ollama":
    # PARSER_VISION_EMBEDS=true + Ollama embeddings
    emit {"embedding_type": "parser_vision", image_path}

elif is_image and not has_text and is_vision_embedding_enabled():
    # Ollama vision model (VISION_EMBEDDING_MODEL set) and image has no caption
    emit {"embedding_type": "image", image_input, model}

elif has_text:
    # captioned image, PDF chunk, plain text, CSV row, …
    emit {"embedding_type": "text", input, model}

else:
    # image with no text and no vision path — log and drop
    SKIP
```

The `has_text` check strips VLM `<end_of_utterance>` artifacts before deciding; whitespace-only captions count as no text.

## The Four Image Branches

### Branch A — Native multimodal (Gemini, Cohere)

- **When:** `is_image` AND provider's `supports_multimodal_embedding() == True`.
- **Request:** `{embedding_type: "multimodal", image_path, text, model, metadata}`. `text` is the cleaned caption or `null`.
- **Dispatcher:** `_process_multimodal_batch`. Reads image bytes, prefers `multimodal_embedding_batch_async`, falls back to per-item `multimodal_embedding_async`.
- **Per-provider batch sizes:** Gemini 6, Cohere 8, default 6.
- **Cohere specifics:** text is dropped before the request (Cohere v2 rejects text + image in the same input); the caption, if present, is preserved elsewhere in the dataset so search still works. Images are sent as base64 data URLs.
- **Legacy tag:** `gemini_multimodal` is still consumed by `_process_multimodal_batch` and by the read path for in-flight jobs.

### Branch B — Parser vision (Ollama + nomic-embed-vision)

- **When:** `is_image` AND `PARSER_VISION_EMBEDS=true` AND `get_embedding_provider() == "ollama"` AND parser `/health` responded. Note: branch A wins if a multimodal provider is configured — this branch only fires when the embedding provider is explicitly Ollama.
- **Request:** `{embedding_type: "parser_vision", image_path, metadata}`.
- **Dispatcher:** Two paths, both call `{OCR_PARSER_URL}/embed-image-batch`:
  - In the Ollama fast path (`_process_embeddings_batch`), `parser_vision` requests are separated from text and POSTed in batches of 8 as multipart form data.
  - For any other provider that somehow reaches the bulk processor, `_extract_and_process_parser_vision` strips these requests out before the bulk processor runs.
- **Output vector space:** 768-dim, shared with `nomic-embed-text` (ADR-046).

### Branch C — Ollama vision model on uncaptioned images

- **When:** `is_image` AND `not has_text` AND `is_vision_embedding_enabled()` (i.e. `VISION_EMBEDDING_MODEL` is set).
- **Request:** `{embedding_type: "image", image_input, model, metadata}`.
- **Dispatcher:** Standard bulk processor via `shared/ai_client/bulk.py`, which routes `embedding_type == "image"` through the `vision_client` factory (`get_image_embedding_response_async`) instead of the normal embedding provider.
- **Rationale:** captioned images go through Branch D instead. This branch is the fallback for images whose VLM captioning failed or was disabled.

### Branch D — Caption + text embed

- **When:** the item has text content and no earlier branch matched. For images, this is the default path when `image_embedding_method = "caption"`.
- **Request:** `{embedding_type: "text", input, model, metadata}`.
- **Dispatcher:** provider-specific:
  - **Ollama** → `_process_embeddings_batch` via `provider.batch_embedding_async`.
  - **Gemini / Cohere** → `_process_multimodal_batch` (text section) via `provider.embedding_async`.
  - **OpenAI / Azure / fallback** → JSONL bulk processor.
- **Special case:** when Branch A is active (Gemini / Cohere), caption-style text from an image item is still routed to Branch A as a `multimodal` request, not to Branch D — the provider handles the image + caption together. Non-image text items still go to Branch D.

## Request Tags Seen on the Wire

| Tag | Branch | Consumer |
|---|---|---|
| `text` | D | `_process_embeddings_batch` (Ollama), `_process_multimodal_batch` (Gemini/Cohere), bulk processor (OpenAI/Azure) |
| `image` | C | Bulk processor → `vision_client` |
| `parser_vision` | B | `_process_embeddings_batch` (inline) or `_extract_and_process_parser_vision` (pre-bulk) |
| `multimodal` | A | `_process_multimodal_batch` |
| `gemini_multimodal` | A (legacy) | `_process_multimodal_batch` accepts for backward compat |

The read side (`create_object_identifier_to_embedding`) treats `image`, `parser_vision`, `multimodal`, and `gemini_multimodal` identically — all produce a vector list under index `[1]` of the response JSONL.

## Search-time Query Embedding

The search endpoint (`GET /dataset/{id}/search`) embeds the user's query string via `get_embedding_response(query, model, task_type="RETRIEVAL_QUERY")`. This is always text-only. For joint-space providers (Cohere / Gemini / Ollama pair) the resulting text vector is in the same space as the stored image vectors, so cross-modal retrieval works. For OpenAI / Azure there are no image vectors to retrieve in the first place.

## Happy-path Recipes (env minimal)

**Local / Ollama with direct image embedding** (the recipe ADR-046 enables):
```
AI_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:11434
EMBEDDING_MODEL=nomic-embed-text:v1.5
OCR_PARSING=true
OCR_PARSER_URL=http://localhost:8085
PARSER_VISION_EMBEDS=true
IMAGE_EMBEDDING_METHOD=vision
```

**Hosted via Cohere** (the recipe this ADR adds):
```
AI_PROVIDER=cohere
COHERE_API_KEY=co-...
EMBEDDING_MODEL=embed-v4.0
IMAGE_EMBEDDING_METHOD=vision
# Pair with a separate chat provider for topic extraction:
# OPENAI_API_KEY=sk-... (CHAT_MODEL=gpt-4o-mini)
```

**Hosted via Gemini** (same capability as Cohere, requires Vertex AI):
```
AI_PROVIDER=gemini
EMBEDDING_MODEL=gemini-embedding-2-preview
GEMINI_EMBEDDING_DIMENSIONS=768
GOOGLE_APPLICATION_CREDENTIALS_JSON={...}
IMAGE_EMBEDDING_METHOD=vision
```

**OpenAI caption-only (no joint space)**:
```
AI_PROVIDER=openai
OPENAI_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small
IMAGE_EMBEDDING_METHOD=caption
# VLM generates captions in the parser; captions are embedded by OpenAI.
```

## Tests That Lock This Spec

Every branch above is pinned by a test in `tests/`. Run `pytest` from the repo root.

| Spec statement | Test |
|---|---|
| Provider capability flags are what the routing code relies on | `tests/test_cohere_provider.py::TestCohereUnit::test_supports_multimodal_embedding` + manual check on Gemini / Ollama / OpenAI in the same file |
| Branch A: Cohere routes every image to `multimodal` regardless of caption | `tests/test_embedding_routing.py::TestCohereRouting::test_cohere_sends_every_image_as_multimodal` |
| Branch A: the caption is preserved on the request object | `TestCohereRouting::test_cohere_multimodal_request_preserves_caption` |
| Branch B: `PARSER_VISION_EMBEDS=true` routes every image to `parser_vision`, including captioned ones | `TestOllamaRouting::test_parser_vision_embeds_routes_all_images_to_parser` |
| Branch C: Ollama with `VISION_EMBEDDING_MODEL` set embeds uncaptioned images via the vision model (Branch D wins for captioned images) | `TestOllamaRouting::test_vision_embedding_model_handles_uncaptioned_images` |
| Branch D: captioned images go to text embedding; uncaptioned images are skipped when no vision path is available | `TestOllamaRouting::test_caption_only_skips_uncaptioned_images`, `TestHostedTextOnlyRouting::test_openai_drops_uncaptioned_images` |
| Pre-computed OCR embeddings bypass the API entirely | `TestPrecomputedEmbeddings::test_precomputed_embeddings_skip_api_request` |
| Pure text datasets hit only Branch D | `TestHostedTextOnlyRouting::test_openai_text_only_dataset` |
| `_process_multimodal_batch` accepts both `multimodal` and legacy `gemini_multimodal` | `tests/test_embedding_dispatch.py::test_multimodal_batcher_accepts_new_and_legacy_tags` |
| Ollama batcher still splits text / parser_vision / other | `test_ollama_batcher_still_handles_parser_vision` |
| Main dispatcher routes by capability AND still has the Ollama branch | `test_main_dispatcher_routes_by_capability_and_keeps_ollama_branch` |
| Read path recognises every tag we emit | `test_read_path_recognises_all_vision_tags` |
| `_process_gemini_batch` alias preserved for legacy imports | `test_gemini_alias_preserved` |
| Fallback `_extract_and_process_parser_vision` still exists | `test_extract_and_process_parser_vision_still_exists` |
| Cohere provider: response parsing tolerates both v1 (`embeddings: [...]`) and v2 (`embeddings: {float: [...]}`) shapes | `TestCohereUnit::test_extract_float_embeddings_v1_shape` + `..._v2_shape` |
| Cohere provider: `input_type` translation | `TestCohereUnit::test_translate_task_type` |
| Cohere provider: base64 data URL encoding + MIME guessing | `TestCohereUnit::test_bytes_to_data_url`, `test_guess_mime` |
| Cohere provider: chat is intentionally unimplemented (forces pairing with another provider) | `TestCohereUnit::test_chat_completion_not_implemented` |
| **Live:** text and image vectors share a dimension (joint space property) | `TestCohereLive::test_text_and_image_share_vector_space` |
| **Live:** cross-modal retrieval sanity — a red 2×2 image is closer to "red" text than "green" | `TestCohereLive::test_cross_modal_retrieval_sanity` |

Live tests are skipped unless `COHERE_API_KEY` is exported. See `tests/README.md`.

## Guidance for Future Changes

**Adding a new embedding provider?**
1. Subclass `BaseAIProvider`. If the provider has a joint text+image space, override `supports_multimodal_embedding()` to return `True` and implement `multimodal_embedding_async` (+ ideally `multimodal_embedding_batch_async`).
2. Register in `shared/ai_client/providers/__init__.py`, `factory.py::create_provider` + `_create_provider_for`, `settings.py::detect_default_provider` + `get_api_key_for_provider`, and the system-settings endpoint `ALLOWED_KEYS`.
3. Update `validate_pipeline_settings` if the provider's vision capability differs.
4. Surface in `AISettingsModal` as a new `EmbeddingProvider` option; update `visionBlocked` if applicable.
5. Add the recipe to every `env.*.template`.
6. **Write the tests.** Add a routing test (following `TestCohereRouting`) and a unit test for the provider (following `TestCohereUnit`). If the provider uses new `embedding_type` tags, update `test_read_path_recognises_all_vision_tags`.

**Adding a new `embedding_type` tag?**
- Both `_process_embeddings_batch` and `_process_multimodal_batch` have to know about it, *or* it has to be routed to the bulk processor via `bulk.py::_detect_request_type`.
- `create_object_identifier_to_embedding` must include it in the vision-tuple.
- `test_embedding_dispatch.py::test_read_path_recognises_all_vision_tags` and the batcher tests must be updated.

**Changing the routing decision tree?**
- Every branch has a test in `test_embedding_routing.py`. Run the whole module and expect explicit failures if you break an assumption — don't silence them. If you intentionally change a branch, update the matching test *and* the corresponding row in the "Tests that lock this spec" table above so the next reader sees the new contract.

**Changing caption handling?**
- Caption cleaning (stripping `<end_of_utterance>`) appears in both Branch A and Branch D; keep them in sync.
- Cohere deliberately drops the caption from the multimodal request. Don't "fix" this without first confirming Cohere's v2 API accepts text+image together — it didn't as of 2026-04.

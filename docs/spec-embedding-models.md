# Embedding Model Selection

LatentLab ships with a curated catalogue of embedding models that users can
switch between from the **AI Settings** modal. This doc is the source of
truth for:

- which models are officially supported,
- how each one is routed to a provider (Ollama-first, HuggingFace fallback,
  OpenAI / Cohere for hosted options),
- how to install / configure each model,
- how to test changes without breaking the pipeline.

See also:

- [`spec-image-embeddings.md`](./spec-image-embeddings.md) — how image items
  are routed to text vs. multimodal vs. parser-vision paths. Swapping an
  embedder can invalidate that routing; the settings modal enforces the
  vision-capable subset.
- [ADR-008](./adr/adr-008-ai-provider-abstraction.md) — base AI provider
  abstraction every embedder plugs into.
- [ADR-047](./adr/adr-047-cohere-multimodal-embeddings.md) — hosted joint
  text/image embeddings via Cohere.
- [ADR-048](./adr/adr-048-multi-embedding-model-selection.md) — this
  feature's decision record.

## Supported models

The catalogue lives in
[`shared/ai_client/embedding_registry.py`](../shared/ai_client/embedding_registry.py).
Each entry has a stable `id` (what the frontend round-trips), a
`primary_provider` (cheapest/most-local), an ordered `fallbacks` list, and
per-provider `provider_models` names.

| Model | ID | Primary provider | Fallback(s) | Dims | Notes |
| --- | --- | --- | --- | --- | --- |
| Nomic Embed Text | `nomic-embed-text` | Ollama | HuggingFace | 768 | Pairs with `nomic-embed-vision` for image embedding. |
| all-MiniLM | `all-minilm` | Ollama | HuggingFace | 384 | Tiny sentence encoder, great for quick iteration. |
| OpenAI `text-embedding-3-large` | `openai-text-embedding-3-large` | OpenAI | — | 3072 | Hosted. Supports Matryoshka dim reduction via `dimensions`. |
| F2LLM-v2 14B | `f2llm-v2-14b` | HuggingFace | — | 4096 | #1 MTEB **clustering** (2026-04). Needs a dedicated endpoint. |
| Qwen3 Embedding 8B | `qwen3-embedding-8b` | Ollama | HuggingFace | 4096 | #1 MTEB **pair classification** (2026-04). |
| Octen Embeddings 8B | `octen-embeddings-8b` | HuggingFace | Ollama | 4096 | #1 MTEB **STS** (2026-04). |

### Why Ollama-first?

Ollama runs locally on the user's machine, has no per-request cost, and is
already wired into every dev + Electron build. For any model Ollama can
host we default to it; HuggingFace and paid APIs are fallbacks for models
that exceed Ollama's public library (F2LLM-14B) or that the user prefers
to offload to a managed endpoint.

## Providers

| Provider | Modes | Typical cost | Credentials |
| --- | --- | --- | --- |
| `ollama` | Local inference, text **and** paired vision | Hardware time only | `OLLAMA_BASE_URL` |
| `openai` | Hosted text-only | Per-token | `OPENAI_API_KEY` |
| `azure-openai` | Hosted text-only | Per-token | `AZURE_OPENAI_*` |
| `cohere` | Hosted multimodal (text + image joint space) | Per-token | `COHERE_API_KEY` |
| `gemini` | Hosted multimodal | Per-token | `GEMINI_API_KEY` |
| `huggingface` | Hosted text-only (serverless + dedicated endpoints) | Per-token or per-endpoint-hour | `HUGGINGFACE_API_TOKEN` (+ optional `HUGGINGFACE_ENDPOINT_URL`) |

The factory (`shared/ai_client/factory.py`) auto-detects the active provider
from env vars in this priority order: explicit `AI_PROVIDER` → Azure →
OpenAI → Cohere → Ollama → HuggingFace → OpenAI fallback.

## Setting up each model

### Nomic Embed Text (`nomic-embed-text`)

```bash
# Bundled automatically in `make run dev` and `make run electron-dev`.
ollama pull nomic-embed-text
export EMBEDDING_MODEL=nomic-embed-text
export AI_PROVIDER=ollama
```

Or via `AISettingsModal`: pick **Local (Ollama)** → **nomic-embed-text**.

### all-MiniLM (`all-minilm`)

```bash
ollama pull all-minilm:l6-v2
export EMBEDDING_MODEL=all-minilm:l6-v2
```

Useful when you need fast turnaround on tiny datasets. 384-dim vectors are
small enough to store on mobile / embedded devices.

### OpenAI `text-embedding-3-large`

```bash
export OPENAI_API_KEY=sk-...
export AI_PROVIDER=openai
export EMBEDDING_MODEL=text-embedding-3-large
```

You can shrink the output dim by passing `dimensions=N` in kwargs (handled
transparently by the OpenAI provider), but the registry entry assumes the
native 3072-dim vector.

### F2LLM-v2 14B (`f2llm-v2-14b`)

The model is too large for the free HF Inference API. Deploy a
[HuggingFace Inference Endpoint](https://huggingface.co/docs/inference-endpoints)
with:

- Model: `ByteDance-Seed/F2LLM-v2-14B`
- Task: feature-extraction

Then:

```bash
export HUGGINGFACE_API_TOKEN=hf_...
export HUGGINGFACE_ENDPOINT_URL=https://<your-endpoint>.aws.endpoints.huggingface.cloud
export AI_PROVIDER=huggingface
export EMBEDDING_MODEL=ByteDance-Seed/F2LLM-v2-14B
```

This is the **MTEB clustering leader** (2026-04), i.e. best choice when the
primary use of LatentLab is cluster discovery and topic extraction.

### Qwen3 Embedding 8B (`qwen3-embedding-8b`)

**Local path (default):**

```bash
ollama pull qwen3-embedding:8b         # ~6 GB Q4; needs 8 GB VRAM or 16 GB RAM
export EMBEDDING_MODEL=qwen3-embedding:8b
export AI_PROVIDER=ollama
```

**Hosted path:**

```bash
export HUGGINGFACE_API_TOKEN=hf_...
export HUGGINGFACE_ENDPOINT_URL=<dedicated endpoint for Qwen/Qwen3-Embedding-8B>
export EMBEDDING_MODEL=Qwen/Qwen3-Embedding-8B
export AI_PROVIDER=huggingface
```

Best choice when your datasets lean multilingual or when the task is paraphrase
/ pair classification.

### Octen Embeddings 8B (`octen-embeddings-8b`)

Hosted on HuggingFace — same setup as F2LLM-14B (`HUGGINGFACE_ENDPOINT_URL`
required). There is no public Ollama library entry at the time of writing;
if you want to host it yourself, convert the HF repo to GGUF and load via
a custom Modelfile:

```
# Modelfile
FROM hf.co/Octen/Octen-Embeddings-8B
PARAMETER embedding true
```

Then `ollama create octen-embeddings:8b -f Modelfile` and set
`EMBEDDING_MODEL=octen-embeddings:8b`. The registry lists this path as a
fallback so the UI surfaces the Ollama option once the user has built it.

Best choice when the core use is **semantic similarity** / retrieval.

## Runtime routing

When the client calls an embedding-dependent endpoint, the backend goes
through this chain:

1. `GET /embedding-models` → returns the registry + the set of providers with
   valid credentials (`available_providers`).
2. User picks a model in the modal; frontend saves
   `embedding_provider` + `embedding_model` via `PATCH /system-settings`.
3. `shared.ai_client.factory.get_embedding_client()` reads those settings
   (DB > env) and returns the matching provider.
4. `processing_server.utils.embeddings.create_embedding_requests_file`
   uses `provider.supports_multimodal_embedding()` and
   `get_embedding_provider()` to decide per-item routing (text /
   parser-vision / multimodal — see
   [`spec-image-embeddings.md`](./spec-image-embeddings.md)).

Switching embedding models **after** a dataset has been processed will leave
old datasets in the previous vector space — search / semantic axis queries
will silently return poor matches. The frontend warns on switch; the CLI
doesn't yet (see ADR-048 for follow-ups).

## Testing

The tests in [`tests/`](../tests/) lock in the behaviour this spec
describes. Run them with:

```bash
pip install pytest aiohttp requests python-dateutil openai tiktoken
pytest                              # all hermetic tests
pytest tests/test_embedding_registry.py -v
pytest tests/test_huggingface_provider.py -v
```

### Live / integration tests

Live tests are opt-in. To exercise the real HF Inference API against a
sentence-transformers model (cheap — serverless covers it):

```bash
HUGGINGFACE_API_TOKEN=hf_... pytest tests/test_huggingface_provider.py -m live
```

Live tests for the 8 B / 14 B models require you to point
`HUGGINGFACE_ENDPOINT_URL` at a dedicated endpoint — these are not run in
CI because they cost money per hour.

## Adding a new model

1. Add an `EmbeddingModelSpec` entry to `shared/ai_client/embedding_registry.py`
   with the right `primary_provider` + `provider_models` mapping.
2. If it needs a new provider, follow the checklist in
   [`tests/README.md`](../tests/README.md#adding-a-new-provider).
3. Add a routing-resolution test in
   `tests/test_embedding_registry.py::TestResolveProviderAndModel`.
4. Update the "Supported models" table above.
5. Mention the install steps in `env.dev.template` (and, if relevant,
   `env.electron.template`, `env.dev-cloud.template`, `env.gcp.template`).

## FAQ

**Q: Can I use HuggingFace as the chat provider too?**
No — in this integration HF is embedding-only. Pair it with OpenAI,
Anthropic, Ollama, or Gemini for topic extraction. This mirrors how the
Cohere integration works.

**Q: Will switching embedders break my existing datasets?**
The new model writes vectors in its own space, which won't cosine-match the
old ones. Existing datasets will keep working for everything that doesn't
re-embed (e.g. visualisation, cluster labels), but *semantic search*,
*semantic axes*, and *idea text* will return noisy results against those
datasets. Re-process the dataset (or rebuild the vector store) after a
model change.

**Q: Why are F2LLM / Octen listed as HuggingFace-primary when I have
Ollama?**
Those models aren't in the public Ollama library (as of 2026-04). The
registry's `fallbacks` list includes Ollama so if you publish a GGUF build
you can still flip the routing via env vars, but we don't default to
Ollama for them because most users won't have the weights.

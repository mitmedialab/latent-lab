# Chat Models

LatentLab uses a chat model for four things during dataset processing —
per-item topic extraction (bottom-up), cluster labeling (top-down),
date-format inference, and image caption enrichment — plus a handful of UI
flows (chat over a dataset, search summarisation, field suggestions).

You pick which model the app uses in **AI Settings → Chat Model**. The
selection persists in the `system_settings` DB row and takes effect on the
next pipeline run (or immediately for UI flows), no restart required.

See `docs/adr/adr-049-chat-model-selection.md` for the architectural
rationale. This doc is the user-facing how-to.

## Curated catalog

These four models ship as first-class options:

| Model            | Provider    | Ollama tag       | Notes                                                                  |
| ---------------- | ----------- | ---------------- | ---------------------------------------------------------------------- |
| **Llama 3.1 8B** | Ollama      | `llama3.1:8b`    | Balanced default; ~5 GB, fine on a recent workstation GPU.             |
| **Gemma 3 1B**   | Ollama      | `gemma3:1b`      | Tiny & fast. Good for laptops or CPU-only boxes.                       |
| **GPT-4o mini**  | OpenAI / Azure OpenAI | `gpt-4o-mini`  | Hosted; best label quality; needs an API key; sends data to OpenAI / Azure. |
| **Mistral 7B**   | Ollama      | `mistral:7b`     | Often punchier at labeling than Llama 3.1 8B; slightly heavier on CPU. |

The canonical definition lives in
[`shared/ai_client/model_catalog.py`](../shared/ai_client/model_catalog.py).
The backend exposes it at `GET /chat-models/catalog`, which also reports
which of the Ollama tags are currently installed on the local Ollama
server.

## Choosing a model from the UI

1. Open the user menu → **AI Settings** (it's the same modal that holds
   embedding model, clustering method, etc.).
2. In the **Chat Model** section, pick a provider:
   - **Local (Ollama)** for Llama / Gemma / Mistral
   - **OpenAI** or **Azure OpenAI** for GPT-4o mini
3. Pick a model from the dropdown.
   - If the Ollama tag isn't pulled yet, the option appears with
     `(not installed — click Pull below)`. A **Pull `<tag>`** button shows
     up under the dropdown; click it and wait for the pull to finish
     (progress is best watched in the Ollama container logs;
     `docker-compose logs -f ollama` for Docker deployments).
4. If you picked a hosted provider, paste the API key in the **API Keys**
   section.
5. Click **Save**. That's it. The next `bottom_up` / `top_down` topic pass
   and every chat call from the UI use the new model.

## Embeddings are separate

Chat models and embedding models are chosen independently. Switching your
chat model doesn't rebuild existing embeddings, and swapping embedding
providers (e.g. Ollama ↔ Cohere) doesn't change your labeling model. See
`docs/adr/adr-047-cohere-multimodal-embeddings.md` for the embedding
picker.

## Using a custom Ollama model (including HuggingFace)

The curated catalog is a convenience; Ollama can serve any model tag it
can resolve.

**Local Ollama library models** — run `ollama pull <tag>` in the Ollama
container, or POST to `/ollama/pull` with `{"name": "<tag>"}`. Once it
shows up in `GET /ollama/models`, it appears in the chat-model dropdown
for the Ollama provider.

**HuggingFace GGUF repos** — Ollama supports the
`hf.co/<user>/<repo>` prefix natively. To bring up a HuggingFace-hosted
chat model, pull e.g.
`hf.co/bartowski/Meta-Llama-3.1-8B-Instruct-GGUF` and select it from the
dropdown. The same resolution path works through `POST /ollama/pull`, so a
future "custom model" text field in the UI will plug in without backend
changes. Large models may need `OLLAMA_CHAT_CTX` turned down to avoid OOM
with `OLLAMA_NUM_PARALLEL > 1`.

A Hugging Face Inference provider does exist
(`shared/ai_client/providers/huggingface_provider.py`, ADR-048 —
`HUGGINGFACE_API_TOKEN` for the serverless Inference API,
`HUGGINGFACE_ENDPOINT_URL` for a dedicated endpoint), but it implements
**embeddings only**: its chat methods raise `NotImplementedError`. For a
Hugging Face-hosted *chat* model use the Ollama `hf.co/…` route above, or
pair the Hugging Face embedding provider with another chat provider through
`CHAT_PROVIDER`.

## Configuring the pre-pulled set (ops)

For Docker deployments the Ollama container pre-pulls the curated set at
startup via `ollama/startup.sh`. Override the list with:

```bash
# env.dev.template / .env
OLLAMA_CHAT_MODELS="llama3.1:8b gemma3:1b mistral:7b"
PULL_CURATED_CHAT_MODELS=true
```

Set `PULL_CURATED_CHAT_MODELS=false` for CI and smoke-test environments
where disk and bandwidth are at a premium. The `CHAT_MODEL` env var is
still pulled unconditionally — the pipeline can't run without its active
chat model.

For Electron (native macOS), models are pulled on demand from the UI (no
container to pre-warm); the **Pull** button drives `POST /ollama/pull`
against the user's local Ollama.app.

## Where each call site lives

Every chat call in the codebase resolves the model name dynamically via
`shared.ai_client.get_chat_model()` (or uses `get_chat_client()` directly),
so switching in AI Settings propagates to all of them:

| Location                                                           | Purpose                                                         |
| ------------------------------------------------------------------ | --------------------------------------------------------------- |
| `processing_server/utils/topics.py`                                | Per-item topic extraction (bottom-up)                           |
| `processing_server/utils/topics_topdown.py`                        | Cluster labeling (top-down)                                     |
| `processing_server/utils/date.py`                                  | Date-format inference                                           |
| `processing_server/utils/caption_enrichment.py`                    | Image caption enrichment for document-context captions          |
| `app_server/main.py`                                               | Search / idea summarisation, chat-over-dataset, prompt helpers  |
| `app_server/format/fields.py`                                      | Schema field suggestions                                        |

`test_chat_model_dispatch.py::TestCallSitesUseDynamicModel` guards the
list so a new call site that hard-codes a model trips the test suite.

## Troubleshooting

- **"No models available" in the Ollama dropdown** — the backend couldn't
  reach Ollama. Check `OLLAMA_BASE_URL`, that the container is healthy
  (`curl $OLLAMA_BASE_URL/api/tags`), and that you've refreshed AI
  Settings. The catalog fallback should still show recommended tags with a
  **Pull** button.
- **Pull button fails with "Ollama not reachable"** — as above. On
  Electron, verify Ollama.app is running.
- **Pull succeeds but the pipeline still uses the old model** — the
  settings cache has a 30-second TTL. Wait a tick, or restart the
  processing server.
- **OOM on large Ollama models with parallel requests** — lower
  `OLLAMA_NUM_PARALLEL` or `OLLAMA_CHAT_CTX` (both in the env template).

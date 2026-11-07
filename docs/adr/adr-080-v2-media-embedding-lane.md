# ADR-080: The v2 media embedding lane (images into the frozen space)

**Status:** Accepted
**Date:** 2026-11-07
**Builds on:** ADR-047 (Cohere multimodal embeddings), ADR-048 (multi-model
selection and the joint-space registry entries), ADR-069 (the v2 ingest
DAG and per-field chunks), ADR-072 (the v2 topic producers), ADR-078 (the
door × feature parity audit, whose CSV row recorded this gap), ADR-079 (the
Dataset Details card)

## Context

The legacy pipeline embeds images. Its step 5 routes every image item by
what the deployment can do (`processing_server/utils/embeddings.py`):

1. a **native multimodal provider** (Cohere embed-v4, Gemini Embedding —
   `provider.supports_multimodal_embedding()`) embeds the image ALONE into
   the same space as the text;
2. a **joint-space vision model** (CLIP, SigLIP2 — registry entries with
   `joint_space=True` and a `vision_provider`) embeds BOTH text and images
   through `shared/vision_client`, so the dataset stays single-space;
3. otherwise the image's **caption** is the text that is embedded
   (`image_embedding_method = "caption"`, the default — the OCR parser's
   VLM writes it, `caption_enrichment.py` enriches it);
4. `include_images = false` drops image items altogether.

The v2 engine had none of it. `chunk_item` stored a mapped image column, a
push item's image or a Generate image as an image-modality `Chunk`
("embedded when the media lane lands"), `embed_item_chunks` filtered
`modality == "text"` and counted the rest as `media_skipped`, nothing wrote
`EmbeddingSpace.modality_coverage`, and an image-only row got no
`item_embedding` and therefore no point. The ADR-078 audit's CSV row says
exactly that. Only the thumbnails job (ADR-078 phase E) read the image
chunks — and it must keep working unchanged.

The v2 engine is the default for the CSV, push and Generate doors since
ADR-078 phase P, so an upload with an image column now embeds LESS than
the legacy pipeline would have for the same images on a folder dataset.

## Decision

Give the v2 embed step a media lane that reproduces the legacy routing,
keyed on the dataset's FROZEN space rather than the deployment globals,
with the same failure discipline the rest of the v2 DAG has (content keys
certify work only while outputs exist; a mismatch is the one signature
error; a failed image never fails an item that has text).

### A. Capability resolver (`shared/ingest/media.py`)

`space_capabilities(space, dataset_settings) -> {"images", "vision_provider",
"chat_provider", "chat_model", "method", "reason"}` decides ONE lane for a
space:

| lane | when | text goes through | images go through |
|------|------|-------------------|-------------------|
| `joint` | `find_joint_space_spec(space.provider, space.model)` names a registry entry with a `vision_provider` (CLIP, SigLIP2) | the vision provider's text encoder, with `get_text_alignment_prefix(model)` where the model needs one (Nomic) | the vision provider's image encoder |
| `native` | `create_embedding_client(space.provider).supports_multimodal_embedding()` (Cohere, Gemini; the provider-name table when the client cannot be built in this process) | the provider, as before | the provider's multimodal API: `multimodal_embedding_batch_async` (96 images per Cohere request) run with `asyncio.run` from the synchronous step, else the sync single call; the image alone, as on legacy |
| `caption` | `shared.ai_client.vision_chat.resolve_vision_chat` finds a vision-capable chat model (dataset `chat_provider` / `chat_model` → AI Settings → env; Anthropic Claude, OpenAI / Azure GPT-4-class and o-series) | the provider, as before | one chat call per image → the caption is embedded through `_embed_texts` and stored in `chunk.chunk_metadata["caption"]` with `caption_model` |
| `none` | none of the above | — | image chunks stay thumbnails; `media_skipped` |

`joint` always wins (the space cannot embed text any other way).
`image_embedding_method` — resolved dataset.settings → AI Settings →
`IMAGE_EMBEDDING_METHOD` → `caption`, the `resolve_topic_modes` pattern —
orders the other two: `vision` tries `native` first and falls back to a
caption, `caption` tries the caption first and falls back to `native`.
Neither leaves a capable space unused; the fallback is named in `reason`.
The resolver never raises and never hits the network. The Nomic text /
Nomic vision pair of the Electron parser is not a v2 lane (its registry
entry has no `vision_provider`, and the space's model would have to be the
text half); it is listed under follow-ups.

`ensure_primary_space` stamps `modality_coverage` at declaration
(`["text", "image"]` when the lane is not `none`, else `["text"]`), re-stamps
it when `heal_unfrozen` re-declares a never-embedded space, and the embed
step appends `"image"` the first time an image vector lands in an older
text-only space (the native and caption lanes do not change text vectors,
so an existing dataset gains images on its next reingest; a joint space is
image-capable from declaration).

### B. Joint-space text routing

`steps._embed_texts(space, texts)` stays THE text seam — the embed step,
`serving_v2` (search bar, `project_query`, `/manipulate`, `/timeseries`),
`concepts_v2` and the bottom-up producer all come through it, and tests
monkeypatch it. For a joint space it now calls
`media.joint_text_vectors` (the vision provider's `text_embedding` with the
alignment prefix) instead of the provider's text API, so queries, axes,
concepts and topic forms land in the same space as the images.

### C. Media fetcher

`media.fetch_media(ref) -> (bytes, mime) | (None, reason)`, never raises:
`http(s)` streamed with `IMAGE_FETCH_TIMEOUT` (30 s) and cut off at
`IMAGE_FETCH_MAX_BYTES` (20 MB; a declared `Content-Length` above the cap
is refused before the body), mime from the `Content-Type` header when it
names an image, a textual body (`text/html`, JSON) refused, else the suffix,
else `image/jpeg` (the legacy default); `data:` URLs (base64 or
percent-encoded); `storage://<key>` through `shared.storage.operations.
get_file`, so a future binary lane can hand it object keys. Local paths
and `file://` are read only with `allow_local=True` (the legacy labeller on
folder items): a ref that arrived in a CSV cell must not read the worker's
filesystem. Fetching arbitrary http(s) URLs from the worker is the legacy
behaviour (thumbnails do it too) and is unchanged.

### D. The embed step

`embed_item_chunks` (`shared/ingest/steps.py`):

- image chunks are skipped — `media_skipped`, reason at DEBUG — when
  `include_images` resolves false (dataset.settings → AI Settings → env)
  or the lane is `none`; the provided-vector lane (push, migration) is
  unchanged and never calls a provider;
- otherwise they join the content-hash reuse query (`image:<ref>` is the
  chunk hash, `ContentPart.part_hash`): a re-delivered row, a modified
  sibling field or another row sharing the URL is never fetched or
  embedded twice (`media_reused`);
- the rest are fetched → embedded by lane (`_embed_images` for
  `native` / `joint`; `_caption_images` then `_embed_texts` for `caption`)
  → written through the ONE `_check_signature` gate together with the
  text vectors (a frozen space now names the offending vector's dims
  instead of "ragged batch"; native and joint spaces share dims across
  modalities, a mismatch is a `SpaceSignatureError` that parks the job
  with nothing half-written);
- a fetch miss or a failed / empty caption is a soft, per-image failure:
  one WARNING naming the dataset, item and ref, an entry in
  `media_failed` (`{chunk_id, ref, reason}`), no `chunk_embedding` row for
  that chunk. An item with text chunks is placed from its text
  (`ItemEmbedding.method = "mean"`); an image-only item completes with
  `embedded: 0` and stays vector-less, so `heal_missing_embeddings`
  (reingest, every Generate collect) force-re-enqueues it. A provider
  error while embedding raises, so the job retries like a failed text
  batch;
- the result dict gains `media_embedded`, `media_reused`, `media_failed`
  and keeps `media_skipped`.

Seams for tests, all module attributes of `steps`: `_embed_texts`,
`_embed_images`, `_caption_images`, `_fetch_media`, `_space_capabilities`,
`_dataset_settings` (the legacy row's `settings`, `{}` on the minimal
schema). `media._vision_client` and `media._caption_one` are the
provider-side seams.

### E. Item vector policy

`embed_item_level` was a token-weighted mean and an image chunk has no
`token_count`. `PipelineSettings.image_item_policy`
(`"blend" | "image_only"`, default blend; mirrored in the vendored MCP
schema, accepted by `PATCH /system-settings`, shown in the AI Settings
modal's Images section and on the Dataset Details card as "Item vector")
decides, through the pure `steps.aggregate_item_vector(entries, policy)`:

- `blend`: an embedded image weighs `IMAGE_CHUNK_WEIGHT`
  (= `DEFAULT_CHUNK_WORDS`, one full text chunk) in the mean →
  `method = "blend"`;
- `image_only`: the item vector is the image vector (the mean of them when
  a row has several) → `method = "image_only"`; text chunks keep their own
  vectors for per-field search (mnist / emoji maps: the picture IS the
  item);
- an item without an embedded image keeps `method = "mean"`, unchanged.

The policy follows the same ladder (dataset.settings → AI Settings →
`IMAGE_ITEM_POLICY` → blend) and is recorded in `ItemEmbedding.method`.

### F. Labelling parity

The v2 top-down labeller (`shared/analysis/topics_top_down.py`) samples
title + lead text; the legacy one also sent the sampled items' images to a
vision-capable chat model. `_lead_images` now adds each sampled item's
first image chunk ref to its sample, and `_llm_label_cluster` sends up to
`MAX_LABEL_IMAGES` (6) of them beside the titles when
`resolve_vision_chat` finds a model that can see (the message shapes are
`shared.ai_client.vision_chat.build_image_content`; the JSON reply goes
through the bottom-up producer's `_chat_json_messages`). A text-only
model, a failed fetch or an unknown provider shape falls back to the text
prompt. The legacy `topics_topdown._chat_supports_vision` /
`_image_to_b64` are thin wrappers over the shared module now, so both
engines take the same decision.

### G. Doors

No door changes: the CSV door already emits the image part from
`field_map["image"]`, push (`processing_server/ingest_v2.py`) and Generate
(`shared/generate/steps.py`) already emit image parts, and
`shared/migration_v2.py` keeps the legacy vector through the provided lane.
The folder door has no v2 lane; when it gets one, its images feed the same
chunk type with `storage://` refs and nothing here changes.

## Consequences

- An image-only CSV row, push item or generated item on a Cohere / Gemini
  / CLIP / SigLIP2 space, or on any space with a vision-capable chat model,
  is now a point, a search hit for a text query, a cluster member and (with
  `image_only`) a picture-placed item. `GET /v2/dataset/{id}/search` ranks
  it with the text rows because query and image share the frozen space.
- The thumbnails job is untouched: it reads the same image chunks by ref
  and still runs after the dataset completes.
- Provider spend: one image embedding (or one caption call + one text
  embedding) per DISTINCT image ref per dataset; re-deliveries,
  reprocesses and shared URLs reuse by hash. Captions are the costly lane
  (one chat call per image) and are the default only when the deployment
  configured `caption` or the space cannot embed images itself.
- Existing v2 datasets on native / caption-capable spaces pick images up
  on their next reingest (`/reprocess`) or append; their text vectors are
  unchanged. Existing datasets on text-only spaces keep behaving as
  before, with the reason at DEBUG per item.
- Not in this ADR: the Nomic text / Nomic vision pair as a v2 joint lane
  (needs the space's model to name the text half and the prefix applied
  from declaration); context-enriched captions (ADR's `caption_enrichment`
  on legacy); audio / video chunks (counted in `media_skipped`); the folder
  door.
- Tests: `tests/test_media_lane.py` (pure: fetcher, capability matrix and
  method preference, item policy, joint-text routing, lane dispatch, soft
  captions, vision-chat shapes, the labeller with and without a vision
  model), the media-lane block of `tests/test_redesign_p2_ingest.py`
  (Postgres: native embed + coverage stamp, hash reuse across rows and
  edits, a failed fetch leaving the text-placed item intact, the image-only
  row's vector, the image-only row that heals after a failed fetch,
  `include_images=false`, a space without a lane, the `image_only` policy,
  the caption lane's metadata, the single signature gate, top-down samples
  carrying image refs), `tests/test_v2_viewer_parity.py::
  test_text_query_ranks_an_image_item_in_v2_search` (the real app: an
  image-only CSV row is a point and outranks the off-topic rows for a text
  query), and `tests/test_thumbnails_v2_job.py` unchanged and green.

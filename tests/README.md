# Tests

Python tests for the shared library and processing server. Uses `pytest`.

> **Note**: Electron native-orchestration tests (JavaScript) live separately at
> `electron-app/test/`. Run with `cd electron-app && npm test` — they use Node's
> built-in `node:test` runner with no extra dependencies. See ADR-024 for what
> they cover.

## What's in here

| File | What it covers |
| --- | --- |
| `test_cohere_provider.py` | Cohere provider — unit tests for response parsing, task-type translation, data-URL helpers, and live integration tests (marked `live`) that hit the real Cohere `/v2/embed` endpoint. |
| `test_huggingface_provider.py` | HuggingFace provider — unit tests for auth, URL resolution (serverless vs. dedicated endpoint), response normalisation (sentence vs. token-level shapes), and chat-not-supported guards. |
| `test_embedding_registry.py` | Embedding model registry — locks in the curated six-model set, their metadata, and the Ollama-first fallback resolver. |
| `test_embedding_routing.py` | `create_embedding_requests_file` — confirms the per-item routing for Ollama (parser-vision / caption-only / vision-model), OpenAI (text-only), HuggingFace (text-only), Cohere (multimodal), pre-computed OCR embeddings, and the text-only-dataset fast path. |
| `test_embedding_dispatch.py` | Static checks that `process_embeddings_requests` keeps dispatching by capability (so the Ollama / multimodal / bulk branches stay wired up). |
| `test_live_sources_registry.py` | URL-sourced adapter registry (ADR-052/053) — git + push specs, `LiveSourceItem`/`LiveSourceChangeSet` shapes, `ingest_push_batch` validation + idempotency, `soft_delete_push_items`, GitHub blob URL helper, path resolvers. |
| `test_push_adapter.py` | `PushSourceAdapter` end-to-end against the partner payload shape — field mapping, soft-delete merge (overlay vs. clobber), `fetch_changes` coalescing + atomic move to `processed/`, dedup-by-`dedupKey` within a batch, HMAC signature helper. |
| `test_tenant_jwt_exchange.py` | RS256 → HS256 JWT exchange logic from `/v1/auth/tenant-exchange` — honest tokens verify, forged / wrong-aud / wrong-iss / expired / missing-claim tokens are rejected, NextAuth-shaped HS256 round-trip. Skips cleanly when `cryptography` / `PyJWT` aren't installed. |
| `test_api_key_helpers.py` | Personal API keys (ADR-054) — `mint_key` shape + uniqueness, `hash_key` SHA-256 hex, `looks_like_api_key` prefix recognition, `parse_bearer` header parsing, and `verify_api_key` against an in-memory SQLite DB (happy path, unknown / revoked / expired / inactive-user rejection, last-used debouncing). |
| `test_device_flow.py` | Device-code authorization (ADR-055) — pending → approve → consume state machine invariants, single-use plaintext semantics, expiry transitions, unique user_code, end-to-end key minted via device flow validates through `verify_api_key`. |
| `test_mcp_storage.py` | MCP credential store — round-trip put/get, trailing-slash normalisation, scoped delete, file mode 0600. |
| `test_convergence_field.py` | Convergence Lens field math (pure numpy/scipy) — overlap vs. disjoint blobs, the semantic-affinity anti-artifact term (2D-close but embedding-orthogonal → density high / convergence 0), gap mode, dataset-size-imbalance invariance, sampling cap, bounds + parameter guards. Skips without numpy/scipy. |
| `test_convergence_regions.py` | Convergence region extraction — component counts, peak-score ordering, `top_n` capping, percentile threshold, sister-group collapse in representative items, payload assembly incl. LLM-label fallback. Skips without numpy/scipy. |
| `test_convergence_endpoint.py` | `GET /dataset/{id}/convergence` against the real app (SQLite-backed) — owner/public/anon auth matrix on both datasets, 422s (model mismatch + density hint, `addl==id`, v2 engine, bad mode/grid), object-storage cache hit + `force=true`, LLM labels, and the `displayed_dataset_ids` auth gate on the QA endpoints. |
| `test_convergence_tool.py` | `find_convergence` agent tool — guidance strings for <2 or >2 displayed datasets (never raises), compact region output + `cited` registration for BOTH datasets, `show_convergence` ui_action emission, chat-only exclusion, error paths, and the `weight_by`/`rank_by` preset mapping with region value/readiness stats. |
| `test_convergence_weighting.py` | Value/readiness-weighted convergence (addendum) — log10 taming of dollar outliers (weight- and density-level ratio bounds), the mid-readiness target kernel, missing-value policies, company-level dedupe of region value totals, `rank_by=value`/`value_trl` re-ranking + graceful degradation, weight-spec parsing, cache-signature sensitivity. Skips without numpy/scipy. |
| `test_parser_status.py` | `shared/parser_status.py` — the launcher-reported OCR parser state (`OCR_PARSER_STATUS_FILE`): `failed` / `unavailable` read as down, `starting` / `ready` / no file do not; `paired_vision_backend()` and the v2 file lane's `parser_enabled()` honour it. |
| `test_mirror_upload.py` | Algorithmic Mirror upload door — the YouTube (HTML + JSON) / TikTok (JSON + txt) / Netflix (CSV, both export shapes) parsers over the synthetic fixtures in `fixtures/mirror_exports/`, and `POST /merge_social_media_files_to_sparse_csv` end to end on the real app (SQLite, storage stubbed): happy paths, `max_*_upload` limits, 401 / 400 / 422 contract, the ADR-074 door gate, `/v1/app` publishing only the mirror door. Run on its own by `.github/workflows/mirror-upload.yml` with `LATENTLAB_REQUIRE_MIRROR_TESTS=1`, which turns its dependency skips into failures. |
| `test_data_stream_range_paging.py` | Progressive-load stream helpers (SQLite) — keyset `after`/`until` ranges on `get_stream_page` / `get_stream_page_map_rows` (disjoint + complete for any range partition, gaps included), the compact map-field rows, the cluster-indexed `build_overview(with_clusters=True)` and its record cap, and the median `get_stream_center`. |
| `test_data_stream_endpoint.py` | `/dataset/slug/{slug}/data?sort=stream` + `/data/bounds` against the real app on Postgres (reuses `test_app_server_auth`'s world): `stream_max` / `median_x,y` / `overview_clusters`, a concurrent-safe range walk that index-pairs with the overview, `fields=map`, legacy `offset` paging unchanged, gzip on JSON bodies, ACL on the new params, v2 bounds; parity of the PostgreSQL-built documents (`get_stream_page_map_json`, `get_metadata_fields_json`) with their Python counterparts over awkward metadata shapes; the `MAX_UNIQUE_VALUES` cap (`unique_count`, `unique_values_truncated`) in the summary, single-field and full views. |
| `test_metadata_summary.py` | The summary / single-field views of the metadata document (`app_server/metadata_summary.py`): numeric stats + sample, capped samples, categorical unique values and the `MAX_UNIQUE_VALUES` cap with its true `unique_count`, empty fields, `pick_field`, the query-param mode resolution. |
| `test_processing_server_recovery.py` | Processing-server liveness: a dead main loop exits for a Docker restart instead of waiting forever on a wedged build (never under Electron), the bounded `wait_for_completion`, the `LATENTLAB_MAX_CONCURRENT_DATASETS` poller cap, Mirror builds `processing` from enrichment on and `error` (not `pending`) on failure — and that every other door's success / failure / incremental / pre-build-retry outcome is unchanged. SQLite-backed, real `Dataset` model. |
| `test_storage_upload_csv.py` | `upload_csv` stores GCS objects with `Cache-Control: no-store` (a read right after an overwrite returned the cached old version on the formerly public bucket); S3 uploads unchanged. |
| `test_storage_bootstrap.py` | `shared/storage/bootstrap.py` (ADR-076, private since ADR-083) — the bucket every self-hosted service prepares at start-up: created with no policy, the anonymous-read policy of an older release removed, an operator's own policy kept, a wildcard principal recognised in every spelling, idempotent, a no-op on GCS, `s3` as a synonym for the `minio` client path, and the `LATENTLAB_OBJECT_STORE_WAIT` contract (no wait → one logged attempt; a wait → retry, then raise). Fake client, no network. |
| `test_content_links.py` | `shared/storage/content_links.py` (ADR-083) — the app-server path a folder dataset's stored file is linked by, the legacy URL into the bucket, the parser over both shapes (quoting, flat names, refusals), the normaliser a browser-bound link goes through, and the Alembic migration `c8d9e0f1a2b3` pinned to the same rules. Pure. |
| `test_object_store_live.py` | `shared.storage` end to end against a REAL S3-compatible store — every `operations.py` call, multipart-sized and non-ASCII keys, and the private-bucket contract (ADR-083): an anonymous GET of a CSV, tile or atlas URL, a listing and a PUT all answer 403, and the bootstrap makes a bucket left anonymously readable by an older release private again. Skips without `TEST_S3_ENDPOINT`; CI's `object-store` job runs it against a `versity/versitygw` service container. |
| `test_mirror_preprocessing_progress.py` | Algorithmic Mirror preprocessing on the processing server — the Enrich and Harmonise stages report monotonic progress, never block the event loop, batch the chat calls, stop rewriting when a provider rejects every row, and hand their rows to the pipeline in memory (`preloaded_rows`). The per-platform network pipelines are stubbed. |
| `test_ingest_memory.py` | Memory-bounded embedding loading for the legacy pipeline — `get_object_embedding_matrix` streams one float32 matrix with the same row set, order and validation the DataFrame path gave UMAP and clustering; with `TEST_DATABASE_URL`, every whole-dataset read is keyset-paged (`_iter_object_pages`) rather than one statement. |
| `test_default_engine.py` | `shared/engine_routing.py` (ADR-078) — the deployment default engine (AI Settings `default_engine` → `LATENTLAB_DEFAULT_ENGINE` → legacy), the tiers above it (request > user / tenant pin), the per-door parity table, the 422 refusals (no v2 lane; author chunking on a live URL source) and seed normalisation. Pure; no database. |
| `test_default_engine_doors.py` | The same knob at every door of the real app on SQLite (the `test_mirror_upload.py` harness, platform build): `/upload/sheet` follows the default and routes a user-tier pin instead of stranding a row, the Mirror merge and `/upload/folder` / `/create-live-dataset` / `/create-live-url-dataset` stay on legacy under a v2 default, the 422s, and `GET` / `PATCH /system-settings` `default_engine`. The v2 front door is a recorder here (it needs Postgres). |
| `test_v2_viewer_parity.py` | Viewer parity for v2 datasets (ADR-078 phases A–O) against the real app on pgvector Postgres, with a v2 dataset built by the real queue (fake embedder and cluster labeller): home-tile counts and job-table progress, the search bar's query projection (k-NN fallback included), cluster labels vs point fields and the overview records, the id-route metadata, summarize, embeddings and content routes, the chat agent's current-dataset tools and a scripted full turn, `/append` as a delta batch with streaming cluster assignment, the `thumbnails_v2` job through a fake toolkit, the ADR-075 timeline field over item metadata, the Organized Grid assignment, semantic axes / timeseries, comparative overlays in every engine pairing (a pickled fake reducer stands in for the legacy model), the Convergence Lens across engines (endpoint and agent tool, cache stamps, v2 metadata weights), synthetic ideas placed in the v2 layout, and the concept-projection slider on v2 (the processing server's job run in-process with a fake AlignedUMAP: variants as projections, `/data?reducer_id=`, variant cluster labels with wire ids, similarities, delete). |
| `test_media_lane.py` | The v2 media embedding lane (ADR-080) without a database: `fetch_media` (data URLs, `storage://` keys, http(s) with the timeout and byte cap, mime from header then suffix, textual bodies and local paths refused, never raises), `space_capabilities` (the joint / native / caption / none matrix and the `image_embedding_method` preference), `aggregate_item_vector` (`blend` / `image_only`), `_embed_texts` routing a joint-space model's text through the vision encoder, lane dispatch and soft captions, the vision-chat allowlist and message shapes, and the top-down labeller sending sampled images to a vision-capable chat model. The Postgres legs are the media-lane block of `test_redesign_p2_ingest.py` and `test_v2_viewer_parity.py`. |
| `test_analysis_audit.py` | The v2 analysis-plane audit (`shared/analysis/audit.py`) and the refresh driver's decision (`shared/analysis/refresh.py`), pure: the version stamps (`shared/analysis/versions.py`), the staleness classification over hand-built facts (current / stale_layout / stale_topics / missing_producer / busy / blocked / legacy), the chat-call estimate, the boot hint, the table, which datasets a refresh touches, and the `topic_methods` pin through `PipelineSettings`. |
| `test_analysis_refresh.py` | Refreshing the v2 analysis plane end to end on pgvector Postgres: a dataset built the pre-parity way (PCA layout, placeholder `kmeans_mid_dim` set with numbered labels, no stamps) is audited as stale, refreshed by the driver inline against the real job handlers (fake chat model and embedder), and comes out with a new promoted generation, both producers ready and stamped, the old set retired, embeddings byte-identical, the status restored, a second run a no-op and `force` rebuilding anyway; busy and live-source datasets are skipped; the boot hint counts the stale dataset. Skips without `TEST_DATABASE_URL`. |
| `test_topic_mode_resolution.py` | `resolve_topic_modes`: the v2 scheduler's topic producer follows the legacy precedence (dataset `topic_methods` / `topic_mode` > AI Settings > `TOPIC_MODE` > top-down; both producers when both are selected). |
| `test_embedding_pair_resolution.py` | `resolve_embedding_space` — the embedding provider/model PAIR is resolved as a pair across the dataset and deployment tiers, an incompatible pair raises `EmbeddingConfigError` with an actionable message, and the settings endpoints refuse one. |
| `test_transfer_dataset.py` | `scripts/transfer_dataset.py` — copy / move one dataset between two deployments on two SQLite databases and two directory buckets: fresh ids with every id-bearing field rewritten (sister groups, thumbnail URLs, content links, cluster-label parents / members, concept exemplars, reducer metadata, the metadata table), owner created from the source user row, slug collisions, the `copied_from` stamp making a re-run a bucket re-sync, the identical-clone skip, the refusals, move deleting the source, the shared-bucket rules, and a pin of the table plan to the legacy models (the v2 lane is `test_transfer_dataset_v2.py`). |
| `test_transfer_dataset_v2.py` | The v2-engine lane of `scripts/transfer_dataset.py` on two scratch pgvector databases: every v2 plane seeded through the real models and copied with fresh ids (vectors round-trip as text; sources, spaces, items, chunk sets, chunks, projections incl. `aligned_to` / `params` / `model_ref`, topic parents and members, WIRE ids in labels and exemplars), the id-keyed `v2/raw/` and `v2/projections/` prefixes and wire-id thumbnails, re-run as bucket re-sync, move purging the source in `purge_v2_dataset` order, and a pin of the known-table list to `V2Base`. Skips without `TEST_DATABASE_URL`. |
| `test_generate_records.py` | `shared/generate/records` — a JSON / XML / CSV response becomes one item per record (found where APIs usually put it, or at `records_path`), nested values flatten to dotted field names, pagination hints are surfaced. Pure functions: no network, no database. |
| `test_generate_web_fetch.py` | The Generate `web_fetch` collector over canned HTTP — one item per record for API responses, `max_pages` pagination, every skipped URL counted with a classified reason, fall-through to the next resolved address, and `CapReached` propagating. The SSRF resolver is stubbed; no DNS, no network. |
| `test_parser_routing.py` | Which files step 2 sends to the OCR parser service (`processing_server/utils/parser_routing.py`) — plain-text / code files are read directly unless `PARSER_EMBEDS` or `PARSER_TEXT_FILES`, documents and spreadsheets always go, images skip under `PARSER_VISION_EMBEDS`, unsupported types are named as such, env flags are honoured. |
| `test_step_progress.py` | Sub-step progress for the long synchronous ingest (`processing_server/utils/step_progress.py`) — `ThrottledProgress` reports the first, one per interval and always the final count as `(fraction, message)`; `threadsafe_reporter` runs the report coroutine on the loop from a worker thread, logs a failed send, drops a cancelled one silently and never raises into the ingest. |
| `conftest.py` | Stubs out `processing_server.utils.data` so tests don't need Google Cloud / PyMuPDF / Docling installed. |

## Running the tests

From the repo root:

```bash
pip install pytest aiohttp requests python-dateutil
# Imported at collection time by the agentic/database/jobs test modules
# (CI installs the same set, plus the provider SDKs — see tests.yml):
pip install numpy scipy scikit-learn hdbscan pandas sqlalchemy pgvector pg8000 python-dotenv pyjwt cryptography
pytest                              # all tests except live
pytest -m live                      # live tests only
pytest -m "not live"                # skip live tests (default CI behaviour)
pytest tests/test_embedding_routing.py -v
```

`make test` runs `pytest -m "not live"`; `make test database`, `make test
mirror` and `make test client` run the other suites described below and in
`CONTRIBUTING.md`.

This table lists the suites whose scope is not obvious from the file name;
every other `test_*.py` opens with a docstring saying what it pins.

### Database-backed suites

The v2 redesign and Generate suites gate themselves on `TEST_DATABASE_URL`
and skip entirely without it — roughly 160 tests, covering the ingest diff
legs, projections/topics, delete-while-processing guards, and the Generate
builder. CI runs them in the `pytest-db` job; to run them locally:

```bash
docker run -d --name latentlab-test-pg -e POSTGRES_PASSWORD=postgres \
    -p 55432:5432 pgvector/pgvector:pg15

# On top of the base set above:
pip install fastapi python-multipart email-validator bcrypt gspread \
    beautifulsoup4 minio google-api-core google-cloud-storage \
    'cloud-sql-python-connector[pg8000]' alembic

export TEST_DATABASE_URL=postgresql+pg8000://postgres:postgres@localhost:55432/postgres
export DB_LOCAL=true AUTH_SECRET=local-test-secret
pytest tests/test_redesign_p1.py                # one file at a time
make test database                              # every gated file, one process each
```

Run these **one file per pytest process**. Each module owns the schema it
needs (`V2Base.metadata.drop_all`/`create_all` plus a minimal legacy
`dataset` table) and they share one database, so a single process over the
whole set lets them tear down each other's tables mid-run. CI therefore
loops file-by-file; giving each module its own schema is a worthwhile
follow-up.

### Live Cohere tests

Live tests are automatically skipped unless `COHERE_API_KEY` is set in the
environment. They hit the real Cohere API, so they need network access and a
valid key:

```bash
COHERE_API_KEY=co-... pytest tests/test_cohere_provider.py -m live -v
```

They confirm the end-to-end path:

- text embedding (sync, async, batch)
- `input_type` handling for `search_query` vs `search_document`
- multimodal image embedding (sync, async, batch)
- text and image vectors share a dimension (joint vector space)
- cross-modal retrieval sanity: a 2×2 red image embeds closer to "a solid red
  image" than to "a solid green image"

**Never commit your API key.** Export it for a single shell and let it drop
out of history, or use a secrets manager.

## Adding a new provider?

When adding another embedding provider:

1. Add a `TestXxxRouting` class to `test_embedding_routing.py` exercising the
   three cases (image + caption, image only, plain text).
2. Drop a unit-test class in `test_cohere_provider.py`-style file covering
   response parsing and `supports_multimodal_embedding()`.
3. If the provider exposes a new `embedding_type` tag, update
   `test_embedding_dispatch.py::test_read_path_recognises_all_vision_tags`.
4. If the provider hosts any of the curated models, add / update the entry in
   `shared/ai_client/embedding_registry.py` and lock the routing in
   `test_embedding_registry.py::TestResolveProviderAndModel`.

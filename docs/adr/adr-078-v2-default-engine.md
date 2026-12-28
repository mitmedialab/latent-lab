# ADR-078: A deployment-level default engine, routed per door by parity

**Status:** Proposed (draft — not yet reviewed by the owner). The built-in
default is `v2` since phase P (see *Implementation status*); a deployment
keeps the 12-step pipeline for new datasets with
`LATENTLAB_DEFAULT_ENGINE=legacy` or the admin AI Settings.
**Date:** 2026-10-18
**Builds on:** ADR-068..072 (the v2 engine), ADR-073 (Generate), ADR-056
(settings tiers), ADR-058 (author chunking), ADR-064 (frontmatter dates),
ADR-071 (`LATENTLAB_V2_PUSH_DATASETS`)

> Numbering: the request asked for `adr-077-v2-default-engine.md`, but
> ADR-077 is already *Admin-only Publishing of Datasets*. This is ADR-078.

## Context

The v2 engine (ingest, serving, analysis — ADR-068..072) is inert by
default: a dataset runs on it only when `dataset.settings.engine == "v2"`.
A read-only probe of the hosted deployments found no dataset with that
flag and an empty `item` table everywhere, months after the engine landed,
while every stack starts a job worker (`LATENTLAB_JOB_WORKERS` defaults to
1 in `docker-compose.yaml:410`, `docker-compose.base.yaml:288`,
`docker-compose.cloud.yaml:246`). The engine was live and idle.

The cause is at the doors. Before this ADR:

- `POST /upload/sheet` routed to `_upload_sheet_v2` only when the
  **request body** carried `settings.engine == "v2"` (the old check at
  `app_server/main.py`, `if (request_overrides or {}).get("engine") == "v2"`),
  and the client never sends an `engine` key (`client/src/hooks/useDatasetUpload.ts`
  and `components/features/upload/LiveUrlUpload.tsx` carry no such field).
- `POST /create-live-url-dataset` read the engine off the **merged** seed
  (`app_server/main.py:5477` before this change), so a user-tier pin
  routed there but not on the CSV door — and on the CSV door the legacy
  branch still *stamped* the user-tier `engine: v2` onto the row without
  routing it, producing a dataset the legacy poller skips
  (`processing_server/parallel_processor.py:457-459`) and no v2 job ever
  advances. The same stamp-without-route hole existed on `POST /upload/folder`
  (`app_server/main.py`, "Folder uploads run on the legacy engine").
- The only doors that forced v2 were Generate
  (`app_server/api/v1/generate/router.py:406`), tenant push behind
  `LATENTLAB_V2_PUSH_DATASETS=1` (`app_server/api/v1/tenants/router.py:294`;
  commented out in every `env.*.template` and passed by no compose file),
  and `make migrate-v2` (`processing_server/migrate_v2.py`).

The owner's position is that v2 should be the default for every way of
uploading a dataset, **assuming every door is actually supported on v2**.
Phase 1 of this work audited that assumption door by door and feature by
feature. The short version: every door that *has* a v2 lane ingests
correctly on it, but the dataset page a viewer then opens loses a large
part of its surface, because most analysis and detail endpoints still
read only the legacy tables. The matrix below is the audit; the design
that follows gives the owner a one-line knob whose blast radius is
limited to the doors that are at ingest parity, and lists exactly what a
viewer loses until the serving gaps close.

## Phase 1 — the parity audit

### A. Ingest doors

| Door | Endpoint / entry | v2 path exists? | What the v2 lane does NOT do that legacy does | Routing under this ADR |
|---|---|---|---|---|
| CSV upload | `POST /upload/sheet` → `_upload_sheet_v2` (`app_server/main.py`, `def _upload_sheet_v2`) | **Yes.** Row → frozen space → v2 `source` → `build_deliveries` → `upsert_batch` → raw-batch retention → `schedule_batch_followups` (projection, topics per `topic_mode`, finalize). Status flips to `complete` in the finalize step (`shared/ingest/steps.py:443-454`). | Dates: `dateutil.parser.parse` only (`shared/ingest/csv_door.py:79-87,157`) — the legacy LLM-inferred strptime format (`processing_server/utils/date.py:32-69`, step 3 at `dataset_processor.py:526`) is not replicated, so an ambiguous `dd/mm` column parses month-first. Image column: at audit time stored as a media chunk, **never embedded**, with **no thumbnails / atlas**, so an image-only row (no text in any content column) got no `item_embedding` and no point. *Thumbnails closed by phase E; embedding closed by ADR-080 (the media lane: native / joint / caption by the frozen space, `include_images`, `image_item_policy`).* `clustering_method` / `hdbscan_*` ignored; see §C. | **Follows the default** (`V2_DEFAULT`) — ingest parity for text-bearing rows. |
| Google Sheets | `GET /upload/sheet/preview` (`app_server/main.py`, `def get_sheet_preview`) fetches the sheet; the client then posts the rows through `POST /upload/sheet` | Same as CSV | Same as CSV | Follows the default (same door). |
| Folder upload | `POST /upload/folder` (`app_server/main.py`, `async def upload_folder`; the dead `/upload/folder_path` door was removed in the open-source hardening change) | **No.** Files land in object storage under `data/{slug}/content/`; the legacy step 2 (`get_data_from_folder`, `processing_server/utils/data.py:1207-1290`) downloads and parses them (OCR parser, PyMuPDF, direct text). v2 has no binary/parser lane (ADR-071 "Not yet"). | Everything (no lane). | **Legacy** (`V2_NONE`); an explicit `settings.engine="v2"` is now a 422 *before* the multi-minute upload; a user-tier pin is normalised to `legacy` on the row. |
| Local live folder | `POST /create-live-dataset` (`app_server/main.py`, `async def create_live_dataset`) — `data_type="live_folder"`, no `source_type` | **No.** Watched by the legacy `LiveSourceWatcher` only. (The v2 `folder` *source type* exists, but it is a different door — `POST /create-live-url-dataset` with `source_type="folder"` and the `LATENTLAB_LOCAL_FOLDER_ROOTS` allowlist, ADR-071.) | Everything (no lane). | **Legacy** (`V2_NONE`). |
| Live URL: git | `POST /create-live-url-dataset` (`app_server/main.py`, `async def create_live_url_dataset`) → v2 branch creates the `source` row and enqueues `source_sync`; the worker runs `processing_server/ingest_v2.py` | **Yes** (ADR-070). All four change legs; at-least-once tokens; webhook re-arm; event-feed → WS bridge (`processing_server/main.py:1182-1200`). | **Binary / non-UTF-8 / > 2 MiB files are skipped** ("skipped until the binary lane lands", `processing_server/ingest_v2.py:33-35,64-83`): PDFs, DOCX, images in a repo vanish, where legacy sends them to the parser. **Frontmatter dates (ADR-064) and mtime dates were not applied** at audit time (no `event_date`; closed by phase F). **Author-level chunking (ADR-058) has no v2 lane** (the sync delivers whole files; `shared/migration_v2.py:110-112` refuses such datasets for the same reason). | **Explicit only** (`V2_EXPLICIT`): the default never moves it; an explicit request or AI Settings pin still routes v2 exactly as before, except that `code_chunking_method="author"` + `engine="v2"` is now a 422 instead of a silent whole-file ingest. |
| Live URL: gdrive | same endpoint, `source_type="gdrive"`; `fetch_changes_v2` in `processing_server/live_sources/google_drive_adapter.py:205` | **Yes** (ADR-071): token-mismatch → full-state recovery, rename retraction. | Same text-only limitation (`ingest_v2._materialize_delivery` is shared): exported Docs/Sheets text works, native PDFs / images / Office files are skipped. No dates. | Explicit only. |
| Live URL: folder source | same endpoint, `source_type="folder"`; `processing_server/live_sources/folder_adapter.py` | **Yes** (ADR-071), read-only watch under the allowlist. | Same text-only limitation; no mtime dates. | Explicit only. |
| Tenant push | `app_server/api/v1/tenants/router.py:285-372` (`_ensure_push_dataset`) + `fetch_changes_v2` in `processing_server/live_sources/push_adapter.py:194` | **Yes** (ADR-071): provided-vector lane, at-least-once batch replay, dims-mismatch quarantine, `group` → `field_map.group`. | Nothing the legacy push lane did better; v2 is the stronger lane here (legacy loses a batch on a crash between the move and the commit). | **Follows the default** (`V2_DEFAULT`); `LATENTLAB_V2_PUSH_DATASETS=1` keeps forcing v2. |
| Algorithmic Mirror | `POST /merge_social_media_files_to_sparse_csv` (`app_server/main.py`, `async def merge_social_media_files_to_sparse_csv`) → `upload_sheet(..., notes="algorithmic_mirror_dataset")` | Technically the CSV lane, **but** the Enrich / Harmonise stages (`algorithmic_preprocessing_pipeline`) run inside the legacy processing server only, gated on `dataset.notes` (`processing_server/parallel_processor.py:261`, `dataset_processor.py:792`). A v2 Mirror dataset would skip title fetching, TMDB/YouTube enrichment and the chat rewrite entirely. | The whole product's value add. | **Legacy** (`V2_NONE`): `upload_sheet` now keys the door on the notes marker, so a v2 default never reaches a Mirror upload. |
| Generate | `POST /generate/conversations/{id}/approve` (`app_server/api/v1/generate/router.py:405-406`) | **Always v2** (ADR-073) — it exists only on v2. | n/a | Unchanged. |
| SDK / MCP | `latentlab_upload_csv` → `POST /upload/sheet`; `latentlab_upload_folder` → `POST /upload/folder`; `latentlab_create_live_url_dataset` → `POST /create-live-url-dataset` (`python/src/latentlab/mcp/client.py:278-364, 480-589, 452-460`; tools at `server.py:182-265`). All three accept `settings` (the vendored `PipelineSettings`, incl. `engine`) and none sets it by default. | Same as the endpoint they call. | `latentlab_wait_for_processing` polls only `status` (`server.py:565-577`), which v2's finalize step sets, so it is engine-agnostic; it times out silently if `LATENTLAB_JOB_WORKERS=0`. | Follows the endpoint. No SDK change. |
| `make migrate-v2` | `processing_server/migrate_v2.py`, `shared/migration_v2.py` | Per-dataset cutover of existing rows. | Refuses author-chunked datasets (`shared/migration_v2.py:110`). | Unchanged; this ADR is about *new* datasets. |

### B. What a viewer loses on a v2 dataset (serving-layer coverage, as audited)

> This table is the audit as of the knob's design. Phases A–E (see
> *Implementation status*) have since closed every row marked in bold
> here; the table is kept as the record of what the audit found.

Every endpoint the dataset page calls (`client/src` inventory), against
`app_server/serving_v2.py` and the v2 branches in `app_server/main.py`
(`grep -n is_v2_dataset app_server/main.py`). "Native v2" = created on
v2; a migrated dataset keeps its legacy rows and gets *stale* legacy
answers from the unguarded endpoints instead of empty ones.

| Page feature | Endpoint(s) | On a native v2 dataset | Evidence |
|---|---|---|---|
| Map points, bounds, progressive load | `GET /dataset/slug/{slug}/data/bounds`, `/data?sort=stream&fields=map` | **Works**, with `stream_key="id"`, offset paging, `overview: []` (no overview placeholders) and every cluster field `None`. | `serving_v2.get_bounds` / `get_data`; `main.py:1527-1530, 1703-1711` |
| Topic labels | `GET /dataset/slug/{slug}/topics`, `GET /topic/{id}` | **Works** (P5 unified topics, `member_count` on the wire). | `main.py:2739-2765, 4831-4836`; `serving_v2.get_topics` |
| Metadata (colour-by, filters, timeline picker) | `GET /dataset/slug/{slug}/metadata` (summary / field / full) | **Works** via `_metadata_view` over `serving_v2.get_metadata_fields`. The **id** variant `GET /dataset/{id}/metadata` has no v2 branch (used by the Convergence Lens panel). | `main.py:3317-3322` vs `main.py:3274-3301` |
| Point detail / selection panel | `GET /object/{id}` | **Works** (chunk-ordinal reassembly). `image` / `thumbnail_url` are the raw media ref. "Nearby items" uses the v2-only neighbours endpoint. | `main.py:2616-2625`; `serving_v2.get_object_detail`; `client/src/components/SelectionPanel/index.tsx:71` |
| Keyword search | `GET /dataset/{id}/keyword-search` | **Works**. | `main.py:3694-3701`; `serving_v2.get_keyword_match_ids` |
| **Semantic search bar** | `GET /dataset/{id}/search` (`client/src/components/Search/utils.ts:38-39`) | **404 "No primary reducer found for this dataset."** The v2 ANN search exists only at `GET /v2/dataset/{id}/search`, which the client never calls. | `main.py`, `def get_search_result` (primary-reducer lookup) vs `def v2_dataset_search` |
| **Cluster colouring / HDBSCAN legend** | `GET /dataset/{id}/cluster-labels` (fires on load: default clustering view is `hdbscan`) | **Silently `[]`** — reads `ClusterLabel`, which v2 never writes; `/data` rows carry `cluster: None`. The map opens coloured by `group`, so a CSV without a group column is a single-colour map with no cluster legend. | `main.py`, `def get_cluster_labels`; `serving_v2._point_row` |
| **Chat / Q&A agent** | `POST /dataset/{id}/qa-agent-stream`, `/qa-agent`, `/qa-search` | **Answers from an empty corpus.** No engine guard; every current-dataset tool (`list_documents`, `search_documents`, `read_document`, `keyword_search`, `count_documents`, field tools, `describe_map`, `find_topics`, `get_ui_capabilities`, citations) reads `Object` / `metadata-table-{id}` / `ClusterLabel`. Only the cross-dataset system tools are v2-aware. | `app_server/agentic_qa.py:2116-2128, 2151, 2221-2246, 2683, 3549-3572` (legacy); `:3000-3338` (v2-aware) |
| **Thumbnails / atlas / "Show thumbnails"** | `GET /dataset/{slug}/atlas`, `/atlas/{file}`, `/thumbnail/{file}`, `POST /dataset/{slug}/generate-thumbnails` | Atlas `{"atlases": [], "metadata": {}}`; files 404; manual generation 500s (no `converted_data.csv` on v2). | `main.py`, `def get_dataset_atlas_data`, `def manually_generate_thumbnails` |
| **Concept projections / latent manipulation** | `GET/POST /dataset/{id}/concepts*`, `GET /dataset/{id}/data?reducer_id=` (the `/concepts` list fires on load in the default display mode) | Lists empty; `POST` is accepted (201) and the processing-server job then fails (loads legacy embeddings, needs the legacy reducer). *Closed by phase N.* | `main.py`, `def create_concept`; `processing_server/concept_projection_job.py:164-184, 432-438, 512-520` |
| **Synthetic ideas** | `POST /dataset/{id}/generate` | Spends the chat + image calls, then 404 "No reducers associated". *Closed by phase O.* | `main.py`, `def generate_data` |
| **Organized Grid** | `POST /dataset/{id}/grid-topic-assignment`, `/lapjv` | Assignment `({}, {})` (reads `Topic` / `ReducedTopic` / `Object.embedding`); lapjv itself is pure math and fine. | `main.py`, `def get_grid_topic_assignment`; `shared/database/utils.py:27-41, 255-261` |
| **Comparative overlays** | `GET /dataset/{id}/data?addl=` | Overlays skipped with a warning when either side is v2. *Closed by phases J and L.* | `main.py:1063-1074, 1115, 1789` |
| **Convergence Lens** | `GET /dataset/{id}/convergence` | 422 when either dataset is v2. *Closed by phase M.* | `main.py:1283-1290` |
| Semantic axes / timeseries | `POST /manipulate/{id}`, `GET /timeseries/{id}` | Empty (legacy `Object` only). | `main.py:3477-3480, 4781-4788` |
| Summary panel | `POST /dataset/{id}/summarize` | LLM called with empty context (`get_text_by_ids` with wire ids). | `main.py:3418-3440` |
| List view embeddings | `GET /dataset/{id}/object-embeddings` | `[]`. | `main.py:2686-2692` |
| Object content / live file download | `GET /dataset/{id}/content/{object_id}`, `/file/{object_id}` | 404 (legacy `Object` lookup with a wire id). | `main.py`, `def serve_object_content`, `def download_live_folder_file` |
| **Append** | `POST /dataset/{id}/append` | 400 "Append is not yet supported for v2-engine datasets". | `main.py:1395-1401` |
| Reprocess | `POST /dataset/{id}/reprocess` | **Works**: live → `source_sync` (manual override), Generate → re-collect, retained CSV → `reingest`, else refit + promote. | `main.py:2065-2222` |
| CSV export | client-side only (`client/src/components/Toolbar/index.tsx:185-227`) | Works for whatever `/metadata` + `/data` served. | — |
| Timeline | `date` on `/data` rows from `item.event_date` | CSV: dateutil-parsed date column. Live / folder: none. | `serving_v2._point_row`; `csv_door.py:157`; `ingest_v2.py:97-102` |
| **Home screen tile: point count** | `GET /dataset` → `num_objects` | **0** — counts the legacy `Object` table only. | `main.py:679-683, 705` |
| **Home screen tile: progress** | `GET /dataset/{id}/progress` → processing server `/progress/{id}` | "No progress information available" for the whole build (the v2 DAG has no entry in the legacy processor's progress map; status stays `processing` until finalize). | `main.py:731-767`; `processing_server/main.py:857` |
| Dataset settings drawer, source panel, sync-now, pause | `GET/PATCH /dataset/{id}/settings`, `/source`, `POST /sync-now` | Work (row-level). | — |

### C. Analysis-plane settings on v2

`topic_mode` is honoured (`shared/ingest/engine.py:555-616`;
`topics_update` per batch for bottom-up, `topics_top_down` once per
layout). **Closed (ADR-072 "Top-down producer, D9 revised"):** the
top-down producer now reads `clustering_methods` / `clustering_method`,
the HDBSCAN knobs, `kmeans_k`, `topdown_sample_size`,
`topdown_hierarchy_depth`, `topdown_min_subcluster_size` and the new
`topdown_cluster_space` through the same tiers as the legacy stage, builds
the HDBSCAN hierarchy, and labels from nearest-centroid samples with body
leads, boilerplate-stripped titles and duplicate avoidance. Every fit
(initial, `/reprocess`, drift refit) resolves its method through
`resolve_projection_method` — the new `projection_method` key, then the
AI Settings, then UMAP where installed — so the v2 layout is UMAP on every
Docker image and the desktop app. At the time of the audit none of that
held: clustering was always PCA mid-dim + k-means and the layout always
PCA, which is how the first maps on the default came up with numbered
duplicate labels (the regression this closes). `concept_seeding_*` has no
v2 counterpart.

### D. Summary of the audit

- **Ingest parity** holds for the CSV / Google Sheets door (text-bearing
  rows), the push door and Generate. It does **not** hold for folder
  uploads, local live folders and the Mirror merge (no lane), nor for live
  URL sources (text-only, no author lane).
- **Viewer parity holds for no door.** On every v2 dataset the search bar
  404s, the chat agent answers from nothing, cluster colouring and labels
  are absent, thumbnails / concepts / grid / overlays / convergence /
  append are unavailable, and the home screen shows 0 points and no
  progress. These are properties of the serving and analysis planes, not
  of any door, so they are the same whichever door is flipped.
- Two latent bugs surfaced: a user-tier `engine: v2` pin produced
  legacy-engine rows stamped v2 on the CSV and folder doors (stranded
  forever), and an explicit `engine: v2` on a live URL dataset with author
  chunking silently ingested whole files.

## Decision

1. **One resolver decides the engine for every new dataset**:
   `shared/engine_routing.py`. Precedence, in the shape every other
   deployment knob already has (`shared/ai_client/settings.py`):

   ```
   request settings.engine  >  user / tenant AI Settings engine
     >  deployment default:  AI Settings default_engine
                            →  LATENTLAB_DEFAULT_ENGINE
                            →  v2   (built-in; legacy before phase P)
   ```

   `get_default_engine()` reads the stored `default_engine` through
   `get_system_settings()` (30 s TTL cache, same as the provider knobs),
   then the environment variable, then the built-in default — `v2` since
   phase P, after the parity phases below closed the viewer gaps. An
   unrecognised value at either tier is logged and skipped; it never
   reads as v2 on its own.

2. **The default moves a door only when that door is at ingest parity.**
   `DOOR_V2_SUPPORT` holds one row per door from `shared/app_registry.py`
   with a level and a reason:

   | Door | Level | Effect of `default = v2` |
   |---|---|---|
   | `sheet` (CSV, Google Sheets, SDK/MCP upload_csv) | `V2_DEFAULT` | routes to `_upload_sheet_v2` |
   | `tenant-push` | `V2_DEFAULT` | newly provisioned push datasets are v2 (as `LATENTLAB_V2_PUSH_DATASETS=1` already did) |
   | `generate` | `V2_DEFAULT` | already v2; unchanged |
   | `live-url` (git, gdrive, folder source types) | `V2_EXPLICIT` | stays legacy, reason logged; an explicit request / AI Settings pin still routes v2 |
   | `folder` (`/upload/folder`) | `V2_NONE` | stays legacy, reason logged |
   | `live-folder` (`/create-live-dataset`) | `V2_NONE` | stays legacy, reason logged |
   | `mirror` (the merge endpoint, detected by its notes marker inside `upload_sheet`) | `V2_NONE` | stays legacy, reason logged |

   Flipping a row is a deliberate one-line edit in that table, pinned by
   `tests/test_default_engine.py::test_parity_levels_match_the_audit`.

3. **An explicit per-request `settings.engine` still wins** — in both
   directions. `legacy` beats a v2 default on every door. `v2` on a
   `V2_EXPLICIT` door routes v2 as before; `v2` on a `V2_NONE` door is a
   **422** naming the reason (previously: a stranded row), raised before
   any upload work. `v2` + `code_chunking_method="author"` on a live URL
   dataset is a 422 (no v2 author lane; the migration refuses for the
   same reason).

4. **A user / tenant AI Settings pin is honoured where a lane exists and
   normalised where none does.** It counts as an explicit ask on `sheet`
   and `live-url` (so a user who pinned v2 in AI Settings now gets a v2
   CSV dataset instead of a stranded legacy row), and on a `V2_NONE` door
   it is logged and the row's `engine` is rewritten to `legacy`.

5. **`dataset.settings` tells the truth.** `apply_engine_decision` stamps
   `engine="v2"` on v2 rows; on legacy rows it rewrites an existing
   `engine` key to `legacy` and otherwise leaves the seed untouched — so
   with the knob unset, a legacy dataset's settings are byte-identical to
   before this ADR (pinned by the door tests).

6. **Every decision is one log line** on the app server
   (`upload_sheet[slug]: engine=legacy (door 'mirror' stays on legacy
   although the deployment default is v2: …)`), so a deployment's routing
   is diagnosable without reading code.

7. **The knob is exposed** as `default_engine` on `GET /system-settings`
   (with `_sources.default_engine`) and `PATCH /system-settings`
   (admin-only, validated to `legacy` / `v2`, `""` clears it), and as a
   select in the admin tier of the homescreen AI Settings modal. The
   environment variable is passed to the app-server services in
   `docker-compose.yaml` (both profiles), `docker-compose.base.yaml` and
   `docker-compose.cloud.yaml` — compose enumerates environment explicitly,
   so a template-only variable never reaches a container (the
   `LATENTLAB_V2_PUSH_DATASETS` trap) — and documented, commented out, in
   every `env.*.template`. Electron reads the `.env` file wholesale.

8. **The built-in default stays `legacy`, and no deployment is changed by
   this ADR.** Setting `LATENTLAB_DEFAULT_ENGINE=v2` (or the AI Settings
   key) is the owner's call, to be made against §B.

### What is deliberately not in this ADR

- No serving-layer or analysis-plane changes. Closing §B is the work that
  makes flipping the knob reasonable; it is listed below with sizes.
- No change to `PipelineSettings.engine` (its vendored MCP copy is
  byte-pinned by `tests/test_mcp_settings_schema_parity.py`; a field
  default would also leak into every SDK call through `exclude_none`).
- No migration of existing datasets (`make migrate-v2` remains the path).
- No change to Generate or to `LATENTLAB_V2_PUSH_DATASETS` semantics.

## Consequences

- With the knob unset or `legacy`: identical behaviour to before, plus the
  two bug fixes (user-tier pins no longer strand rows; explicit v2 on a
  door without a lane is refused) and one log line per creation.
- With the knob at `v2`: new CSV / Google Sheets / SDK uploads and new
  push streams land on v2 with the §B losses; everything else stays on
  legacy and says why in the log. The owner can confine the change to a
  single tier (environment variable for a whole stack, AI Settings for an
  override an admin can flip back without a redeploy).
- Tests: `tests/test_default_engine.py` (47 pure tests: the three tiers,
  the parity table, refusals, author chunking, seed normalisation) and
  `tests/test_default_engine_doors.py` (21 tests against the real app on
  SQLite: every door under unset / env / AI Settings / explicit / user-pin,
  the Mirror merge, the 422s, `/system-settings`). The v2 front door
  itself keeps its Postgres suites (`tests/test_redesign_p2_front_door.py`
  and the app suite); the door tests replace it with a recorder.

## What the owner must decide

1. **Whether to keep the built-in default at `v2`** (phase P flipped it,
   with every viewer feature of the audit at parity — phases A–O). The
   switch is one line per deployment: `LATENTLAB_DEFAULT_ENGINE=legacy`
   (the compose files pass it through, defaulting to `v2`) or the admin
   AI Settings "Processing Engine" select. Precondition for v2: a job
   worker — every Docker stack starts one (`LATENTLAB_JOB_WORKERS`
   defaults to 1) and the Electron launcher forces one; the home tile
   says "waiting for a job worker" when none runs. Existing datasets are
   unaffected: the engine is decided once, at creation, and stored on the
   row, so legacy datasets keep processing, serving and reprocessing on
   the 12-step pipeline, and the two engines mix on one map (overlays and
   the Lens work in every pairing). Recommendation: watch one real upload
   end to end on the dev stack (job worker draining, the tile's progress
   ladder, the map, a concept), then production.
2. **What still differs on v2** (engine-wide, independent of this ADR):
   the live URL binary / parser lane and the author lane (hence
   `live-url` stays explicit-only), the Mirror enrichment stages, the
   folder doors (no v2 lane), and the analysis-plane knobs
   (`clustering_method`, the HDBSCAN parameters, `projection_method`)
   that the v2 top-down producer does not read yet (§C).
3. **Whether live URL sources should follow the default once the binary
   lane and frontmatter dates land**, or stay explicit-only until the
   author lane exists too (the `DOOR_V2_SUPPORT` row is the switch).
4. **Whether the Mirror product should ever run on v2** — it would need
   the Enrich / Harmonise stages as v2 job kinds; today the answer is no.
5. **Whether `LATENTLAB_V2_PUSH_DATASETS` should be retired** in favour of
   the default (it is now redundant when the default is v2, and still the
   only way to put *only* push streams on v2).
6. **Whether a user-tier `engine` pin should remain settable at all**
   (`PATCH /v1/auth/me/settings` accepts it). This ADR honours it; the
   alternative is moving `engine` to the admin tier.

## Implementation status (kept current as the phases land)

The default-engine knob (this ADR's Decision) landed first. The viewer gaps
in §B are being closed engine-wide in phases, each with Postgres-backed
tests in `tests/test_v2_viewer_parity.py`:

- **Phase A — a v2 dataset is usable (done).** `GET /dataset/{id}/search`
  places the query with the promoted projection's model
  (`serving_v2.project_query`; k-NN fallback = the legacy rule);
  `GET /dataset` counts v2 items; `GET /dataset/{id}/progress` answers from
  the job table (`serving_v2.get_progress`: stage ladder, "Complete", root
  failure, "waiting for a job worker"); the id-route `/metadata`,
  `/summarize`, `/object-embeddings`, `/content/{id}` and `/file/{id}` have
  v2 branches.
- **Phase B — clusters (done).** `/data` rows and the bounds `overview`
  carry `cluster` / `*_cluster_topic` from the dataset's cluster topic set
  (top-down when ready, else bottom-up; `serving_v2.cluster_assignments`,
  a per-page join), and `GET /dataset/{id}/cluster-labels` serves that
  set's nodes as labels (wire ids, inverted hierarchy levels, subtree
  members for internal nodes, echoed `clustering_method`).
- **Phase C — the chat agent on v2 (done).** `app_server/qa_v2.py` is the
  v2 document store (`V2Docs`: items as documents, wire ids, chunk text,
  item metadata, the cluster topic set as `ClusterLabel`-shaped rows) and
  `agentic_qa.py` resolves it once per session (`_v2_docs`, via
  `session.get`, so the stubbed unit tests stay on the legacy path).
  Every current-dataset tool — list / search / read / keyword / count /
  field values / rank, capabilities, describe_map, find_topics,
  highlight_topic, focus_object, metadata filters — answers from v2;
  citations and topic chips resolve wire ids (`find_convergence` runs on
  v2 since phase M).
- **Phase D — `/append` (done).** `POST /dataset/{id}/append` on a CSV-backed
  v2 dataset translates the canonical-keyed items back through the
  source's field map and pushes them as a DELTA batch (`upsert_batch`,
  `snapshot=False`), retains the batch for `/reprocess`, flips the row to
  `updating` and lets the usual follow-ups finalize it; live, push and
  generated datasets answer 400 (their source owns their rows). With it
  came the ADR-072 "streaming assign" follow-up: `topics_assign`
  (`shared/analysis/topics_top_down.py`) joins later-batch items to the
  nearest existing top-down cluster (raw-space cosine to the leaf's mean
  member vector) and drops retracted members, so appended / synced /
  pushed points are coloured and counted; `schedule_batch_followups`
  enqueues it whenever a ready top-down set exists.
- **Phase E — thumbnails (done).** `thumbnails_v2`
  (`shared/analysis/thumbnails.py`, enqueued after every batch that
  touched items, never a finalize dependency, never a failed job) stores
  a PNG per item with an http(s) image chunk under
  `thumbnails/{slug}/{wire_id}.png` and repacks the atlases from every
  stored tile, through the processing server's `utils/thumbnail.py`
  (reached by a seam; the step reports `skipped` where that toolkit is
  not on the path). Incremental: stored tiles are never re-downloaded.
  Known gap shared with legacy: `DELETE /dataset/{id}` does not remove
  the `thumbnails/{slug}/` prefix from object storage.
- **Phase F — dates on live URL items (done).** `ingest_v2` dates every
  synced file like the legacy folder ingest does (ADR-064): the YAML
  frontmatter date for text formats, honouring `date_frontmatter_key`
  (unset = auto, `off` = mtime), else the file's mtime — so a v2 git /
  Drive / folder dataset has a populated timeline. The live-URL parity
  reason in `DOOR_V2_SUPPORT` now names only the binary lane and the
  author lane.
- **Phase G — the ADR-075 timeline field on v2 (done).**
  `timeline_field.resolve_timeline_capabilities` classifies
  `item.metadata[field]` when a dataset has no legacy metadata table, and
  the agent's v2 capabilities honour the owner's `settings.timeline_field`.
- **Phase H — Organized Grid (done).** `grid-topic-assignment` on a v2
  target builds the same `TopicTreeHierarchy` over the cluster topic set's
  leaves and assigns items by MEMBERSHIP (folded-out clusters map to the
  nearest kept leaf; a set smaller than the branching factor uses the
  deepest non-empty level); user-added topics appear in the tree but
  collect no members; `/lapjv` was already engine-agnostic.
- **Phase I — semantic axes and timeseries (done).** `/manipulate/{id}` and
  `/timeseries/{id}` embed the axis words in the dataset's FROZEN space
  and score keyset-paged item vectors (same sign and scale conventions as
  legacy); the agent's `set_semantic_axes` is enabled on v2 again.
- **Phase J — comparative overlays on a v2 base (done).**
  `GET /dataset/{id}/data?addl=` places an overlay's vectors — a v2
  dataset's item embeddings (same provider / model / dims required) or a
  legacy dataset's object embeddings (same model and dims) — with the
  base's promoted projection model; a mismatch is skipped with a warning,
  never mis-plotted. Computed per request (no materialised overlay rows
  yet).
- **Phase K — the topic producer follows the legacy precedence (done).**
  `shared.ingest.engine.resolve_topic_modes`: the dataset's
  `topic_methods` / `topic_mode`, else the admin AI Settings, else
  `TOPIC_MODE`, else top-down (the v2 scheduler used to default to the
  per-row bottom-up producer and ignore the AI Settings). Both producers
  run when both are selected. `tests/test_topic_mode_resolution.py`.
- **Phase L — v2 overlays on a LEGACY base (done).** Both `/data` routes
  transform a v2 overlay's item vectors with the base's reducer model
  (`serving_v2.legacy_overlay_rows`; same-model required, a model that
  refuses the vectors is skipped loudly); rows carry wire ids, the
  overlay's cluster fields and the base's `reducer_id`. With phase J every
  engine pairing overlays in either direction.
- **Phase M — the Convergence Lens across engines (done).**
  `convergence.load_pair_points` supplies both sides' points in A's layout
  whatever engine each is on (a v2 A's layout is its promoted projection;
  B is placed exactly as the overlay draws it); `embedding_model_of`
  reads a v2 side's frozen space; the metadata helpers weight a v2 side
  from `item.metadata`; the artifact key carries a per-side content stamp
  (count, highest id, highest version) so a live v2 side invalidates its
  own cache; the endpoint's 422 guard and the agent's decline are gone
  (`find_convergence` uses the promoted projection as the shared space).
- **Phase N — concept projections / latent manipulation on v2 (done).**
  `shared/analysis/concepts_v2.py` is the lane both servers share: the
  job (`processing_server/jobs/concept_projection_job.py`, engine-aware
  via `settings.engine`) loads item vectors by wire id, embeds the
  description in the FROZEN space (no deployment-model check), aligns
  k=0 to the promoted layout, stores each variant as a `projection` row of
  method `concept_variant` / state `variant` (invisible to refit,
  promotion and retention) keyed to the legacy `Reducer` row that remains
  the client-facing variant id, and labels clusters from v2 item texts
  (`extract_topics_topdown(sample_fn=…)`) into `cluster_label` with wire
  member ids. `POST /concepts` checks the frozen space instead of the
  deployment model; `/data?reducer_id=` serves the variant with its
  labels' assignment; `/cluster-labels?reducer_id=` reads the same rows;
  `/similarities` scores item vectors; delete removes the projections.
  The client's slider is unchanged.
- **Phase O — synthetic ideas on v2 (done).** `POST /dataset/{id}/generate`
  embeds the idea in the frozen space and places it with the promoted
  projection model.
- **Phase P — the built-in default is `v2` (done).**
  `BUILTIN_DEFAULT_ENGINE = "v2"` in `shared/engine_routing.py`, the
  compose files default `LATENTLAB_DEFAULT_ENGINE` to `v2`, the env
  templates and the admin select say so. The routing itself is
  unchanged: the default still moves only `sheet`, `tenant-push` and
  `generate`; `live-url` stays explicit-only and the doors without a lane
  stay on legacy with the reason logged. `LATENTLAB_DEFAULT_ENGINE=legacy`
  (or the AI Settings) restores the previous behaviour byte for byte —
  `tests/test_default_engine.py::test_env_legacy_is_the_one_line_opt_out`,
  `tests/test_default_engine_doors.py` (the knob unset / `legacy` / `v2`
  matrix at every door).
- **Phase Q — the media embedding lane (done, ADR-080).** Image chunks
  (the CSV image column, a push item's image, a generated item's image)
  are embedded into the frozen space by the lane the space supports —
  joint (CLIP / SigLIP2 through the vision provider, text included),
  native (Cohere / Gemini, the image alone) or caption (a vision-capable
  chat model's description embedded as text) — reusing by content hash,
  honouring `include_images` and `image_embedding_method`, with
  `image_item_policy` deciding the item vector and the top-down labeller
  showing sampled images to the chat model. `modality_coverage` is
  stamped. `tests/test_media_lane.py`, the media-lane block of
  `tests/test_redesign_p2_ingest.py`,
  `tests/test_v2_viewer_parity.py::test_text_query_ranks_an_image_item_in_v2_search`.
- **Phase R — the v2 file lane, phase 1 (done; ADR-081).** The live sync
  reads PDF (text layer, pypdfium2) and DOCX / PPTX / XLSX (stdlib)
  in-process, every file delivery carries metadata (`group` = MIME type as
  on legacy, plus `folder`, `top_folder`, `extension`, `size_bytes`,
  `parser`, `pages`), the diff engine refreshes metadata / title / link on
  unchanged content, `/reprocess` on a v2 live dataset re-reads the whole
  source, and skipped files are counted by reason. The `folder` source —
  the door the filescape desktop app creates every landscape through, with
  an explicit `engine: v2` — has its own parity row
  (`LIVE_SOURCE_V2_SUPPORT`, still `V2_EXPLICIT`). `tests/test_v2_file_lane.py`,
  `tests/test_redesign_p2_doors.py`.
- **Phase S — the v2 file lane, phase 2 (done; ADR-081).** With
  `OCR_PARSING=true`, scanned PDFs and `.doc` / `.ppt` / `.xls` files are
  delivered as `raw_ref` items and read by the parser service in the
  per-item `parse` job (`processing_server/utils/document_parse.py`); the
  text reaches `chunk` through the parse job's result; a parser miss is a
  per-item soft failure that Reprocess retries.
- **Phase T — the v2 file lane, phase 3 (done; ADR-081).** Image files
  of file sources are image items (identity = the file's bytes) embedded
  by the ADR-080 lanes from the local file, delivered only when the frozen
  space has an image lane; `thumbnails_v2` renders tiles from local images
  and from PDFs whose link is the local file. `file://` refs are opened
  only for file-source items, under an allowed source root.
- **Phase U — the paired Nomic text + vision lane (done; ADR-081).** A
  Nomic text space declared where the parser's Nomic vision embedder runs
  is marked `task_type="search_query"`: its texts carry the alignment
  prefix (`steps._embed_texts`) and its images are embedded by the
  parser's `/embed-image-batch` (lane `paired`), a soft per-image miss
  when the parser is down. Unmarked Nomic spaces are untouched.
- **Phase V — the folder doors follow the default (done; ADR-081 phase
  4).** `DOOR_V2_SUPPORT["live-folder"]` and
  `LIVE_SOURCE_V2_SUPPORT["folder"]` are `V2_DEFAULT`: `POST
  /create-live-dataset` and the live-URL door's `folder` source create the
  same v2 folder source; a folder outside the folder-source allowlist
  stays on the legacy watcher. This is the first change to a door level
  since phase P. The multipart `/upload/folder` door stays `V2_NONE`.
- **Still legacy-only** — the author lane; text-preview tiles; the Mirror enrichment stages as v2 job
  kinds; the multipart folder door; the Ollama-served
  Nomic vision model as a paired backend. `DOOR_V2_SUPPORT` levels were
  unchanged by phases A–U.


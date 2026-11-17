# ADR-081: The v2 file lane (documents and per-file metadata for folder sources)

**Status:** Accepted (phases 1–4 and the paired lane landed)
**Date:** 2026-11-17
**Builds on:** ADR-069 (the v2 ingest DAG), ADR-070 (the live bridge),
ADR-071 (the v2 `folder` source), ADR-074 (branded deployments: filescape),
ADR-078 (the door × feature parity audit), ADR-080 (the media lane)

## Context

The filescape desktop app has one way to create a dataset: its New
Landscape sheet posts `POST /create-live-url-dataset` with
`source_type: "folder"` and `settings.engine: "v2"`. So filescape **does**
run on the v2 engine, on every landscape — the two legacy folder doors
(`/upload/folder`, `/create-live-dataset`) are open in its gating table but
no filescape screen calls them.

What it got from v2 was much less than the legacy folder lanes give:

| Capability | Legacy folder lanes | v2 folder source before this ADR | After phases 1–3 |
|---|---|---|---|
| Plain text / code | read directly | read (≤ 2 MiB, UTF-8) | unchanged |
| PDF | parser service, or pypdfium2 text | **skipped** (not UTF-8) | text layer via pypdfium2 |
| DOCX / PPTX / XLSX | parser service | **skipped** | text via the standard library |
| Scanned PDF, `.doc` / `.ppt` / `.xls` | parser service (OCR / docling) | skipped | parser service, one `parse` job per file, when `OCR_PARSING` is on (phase 2); otherwise skipped, counted by reason |
| Images | vision embed or parser caption | skipped | image items through the ADR-080 lanes when the space has one (phase 3); otherwise skipped, counted by reason |
| `group` (colour by file type) | MIME type | **none**: no metadata, and the door's `source` row had no field map | MIME type |
| Other metadata | none | none | `folder`, `top_folder`, `extension`, `size_bytes`, `parser`, `pages` |
| Date | mtime / frontmatter | mtime / frontmatter (ADR-078 phase F) | unchanged |
| Link to the file | `file://` + download endpoint | `file://` + download endpoint | unchanged |
| Tiles (PDF page, image) | step 9 | none (`thumbnails_v2` fetches http(s) only) | local images and PDF first pages (phase 3; PDFs on the `folder` source) |
| Change detection | watchdog events | manifest diff every 60 s (`source_sync`) | unchanged |
| An existing dataset picking up new capability | n/a | `/reprocess` synced only the delta since the last token | `/reprocess` re-reads the whole source |

A folder of PDFs — the common case for a personal folder — produced a
"complete" landscape with no points, and the only trace was one WARNING
per file in the processing-server log.

Electron itself needed nothing: the launcher forces one job worker, pins
`LATENTLAB_LOCAL_FOLDER_ROOTS` to the home directory for the filescape
brand, and preflights pgvector in the bundled PostgreSQL.

## Decision

### Phase 1 (this ADR's implementation)

1. **Documents are read in-process, at materialisation.**
   `processing_server/utils/document_text.py` extracts the text layer of a
   PDF with pypdfium2 (PDFium ships in the wheel, so it works in the DMG)
   and the text of DOCX / PPTX / XLSX with the standard library (they are
   ZIP archives of XML). No service round trip: a first sync of thousands
   of files stays minutes, inside the one `source_sync` job. The lane is
   shared by every filesystem source (`folder`, `git`, `gdrive`).
2. **Every file delivery carries metadata** (`ingest_v2.file_metadata`):
   `group` is the MIME type, exactly what the legacy lane records, and the
   live-source `source.config` maps it (`shared.live_sources.
   v2_source_config`, one definition for the door and the sync; a source
   row created without the map is healed on its next sync). Metadata is
   not part of the content hash.
3. **A metadata-only change reaches the item.** `upsert_batch`'s
   "unchanged" leg now refreshes `item.metadata`, `title` and `link` from
   the delivery when they differ (`BatchResult.refreshed`): no version
   bump, no jobs. This holds on every door — a CSV re-upload that changes
   only a metadata column used to be dropped.
4. **`/reprocess` on a v2 live dataset re-reads the whole source**
   (`full_state` in the `source_sync` payload withholds the sync token).
   Content hashes keep unchanged files a no-op; files an older release
   skipped become items, and items it ingested gain their metadata.
5. **Nothing is skipped silently.** The sync result and one INFO line per
   sync count the changed files that produced no item, by reason.
6. **Routing tells the truth.** The `folder` source has its own parity row
   (`engine_routing.LIVE_SOURCE_V2_SUPPORT`), still `V2_EXPLICIT`: the
   deployment default does not move it, filescape's explicit ask does.
   Platform and Mirror behaviour is unchanged.

Limits: `LATENTLAB_V2_MAX_DOCUMENT_BYTES` (200 MB, the file) and
`LATENTLAB_V2_MAX_DOCUMENT_CHARS` (1,000,000, the extracted text) beside
the existing `LATENTLAB_V2_MAX_TEXT_BYTES`.

### Phase 2 (landed): the parser at the `parse` step

1. **Parser-only files travel as raw refs.** With `OCR_PARSING=true`
   (the desktop app's default), a scanned PDF (pages, no text layer) and a
   `.doc` / `.ppt` / `.xls` file are delivered with
   `raw_ref = file://<path>`, no inline parts, and the SHA-256 of the
   file's bytes as content identity (`ingest_v2._raw_delivery`). A PDF
   with a text layer stays on the in-process lane. With the parser off
   they are skipped and counted, as in phase 1.
2. **The `parse` job reads the file.** `steps.parse_item` →
   `_parse_raw_item` → `processing_server/utils/document_parse.py`, which
   calls the same parser client the legacy step 2 uses, one file per job:
   parallel with the worker pool, visible on the progress ladder, retried
   by content key only when the bytes change, and never inside
   `source_sync`. The step commits before the call, so no transaction
   idles through a long parse. The path is checked against the roots a
   live source may occupy (the folder allowlist, the git / Drive working
   trees) before anything is opened.
3. **The text rides in the parse job's result** to the `chunk` step
   (`parse_job_id` in the chunk payload) — the same place inline parts
   already live, so there is no new storage prefix to purge, transfer or
   leak. `item_version.parser_id` records the provenance.
4. **A parser miss is a per-item soft failure**, like an image the media
   lane could not fetch: one WARNING, a `parse_failed` result, `chunk` and
   `embed` skip, and the item stays active without a vector. One
   unreadable scan never errors a dataset.
5. **Reprocess retries.** The full re-read calls
   `heal_missing_embeddings` for file sources, force-re-enqueueing the DAG
   of every active item without a vector — the scans parsed while the
   parser was down.

Not in phase 2: layout-aware parsing of PDFs that already have a text
layer (they keep the fast lane), and parser-extracted images.

### Phase 3 (landed): image files and tiles for local files

1. **An image file is an image item** (`ingest_v2._image_delivery`): one
   media part whose ref is the local file. Its identity is the SHA-256 of
   the file's bytes (`ContentPart.content_hash`, which becomes the chunk's
   content hash), because the ref of an image edited in place does not
   change: the edit is a new version and the old vector is never reused.
2. **The ADR-080 lanes embed it.** The embed step reads the local file
   through `steps._fetch_item_media`, which opens a `file://` ref only
   when the item's source is a file source (`FILE_SOURCE_TYPES`: folder,
   git, gdrive) AND the path resolves under an allowed source root
   (`shared.live_sources.local_source_file`). A `file://` ref on any other
   source — a CSV cell, a push payload — stays refused, as before. The
   `parse` step's raw-file read gained the same source check.
3. **Image files are delivered only when they can get a vector**
   (`ingest_v2._image_policy`): `include_images` on and an image lane on
   the frozen space (joint, native or caption). Without a lane every image
   would be an item with no point on the map; they are skipped and counted
   with the reason instead, and Reprocess delivers them once a lane
   exists. With the desktop app's default models (a text-only local
   embedding model and a chat model that cannot see images) that lane is
   the paired lane below.
4. **Tiles.** `thumbnails_v2` renders a tile from the local file for a
   file source's image items and for PDFs whose link is the local file
   (first page, `render_pdf_page`) — the `folder` source; a git / Drive
   PDF links to its remote page and gets no tile yet. The same path check
   applies. A stored tile is kept, except a local file's when its item was
   created or modified by the batch (`refresh_items` in the job payload):
   same path, new bytes.

Not in phase 3: text-preview tiles (the legacy step 9 draws them), tiles
for Office documents, and local images in the top-down labeller's samples.

### The paired lane (landed): Nomic text + Nomic vision

The desktop default embeds text with `nomic-embed-text` and the legacy
engine embeds images with `nomic-embed-vision` (the parser service's
`/embed-image-batch`, `PARSER_VISION_EMBEDS=true`). The two encoders share
one 768-dim space only when every text carries the `search_query: `
prefix; the legacy engine always adds it, v2 did not.

1. **The pairing is a property of the space, decided while nothing is
   embedded.** A Nomic text space declared where the paired vision backend
   runs (`OCR_PARSING=true` and `PARSER_VISION_EMBEDS=true`) records
   `embedding_space.task_type = "search_query"`
   (`media.paired_text_task_for`, stamped by `ensure_primary_space`; a
   never-embedded space is re-stamped on `heal_unfrozen`, because the door
   that created the row may run without the parser's environment and the
   worker that embeds has it). A space with vectors is never re-declared.
2. **Every text of a paired space is prefixed** in `steps._embed_texts`,
   the one text seam — chunks, captions, search queries, semantic axes,
   concept descriptions, topic names.
3. **Images go to the parser's vision embedder**
   (`media.embed_images_paired`, lane `"paired"` in
   `space_capabilities`), 8 per request. The parser is a local, optional
   process, so its failure is a per-image soft miss — never a failed job —
   and Reprocess retries the vector-less images.
4. **A Nomic space without the marker never gets the lane**: every v2
   Nomic dataset created before this change holds unprefixed text vectors,
   and image vectors must not be mixed into it. Its image files stay
   skipped (or captioned, with a vision-capable chat model). A new
   landscape of the same folder is paired.
5. A comparative overlay between two v2 datasets now also requires the
   same text task: a paired and an unpaired Nomic dataset are not the same
   space.

Known gaps: a dataset migrated from the legacy engine (`make migrate-v2`)
carries prefixed vectors but no marker, so its v2 queries are embedded
without the prefix — that predates this change and is not fixed here. The
Ollama-served vision model is not a paired backend yet (only the parser).

### Phase 4 (landed): the default

1. **The `folder` source follows the deployment default**
   (`LIVE_SOURCE_V2_SUPPORT["folder"] = V2_DEFAULT`): `POST
   /create-live-url-dataset` with `source_type="folder"` creates a v2
   dataset without an explicit `settings.engine`. git and gdrive sources
   stay explicit-only (no author lane).
2. **`POST /create-live-dataset` follows it too**
   (`DOOR_V2_SUPPORT["live-folder"] = V2_DEFAULT`). On v2 the door creates
   the same dataset as (1) — `source_type="folder"`, manifest sync every
   60 s through `source_sync` instead of the legacy watchdog watcher. The
   picker's root and the folder-source allowlist are separate deployment
   decisions, so a folder the allowlist refuses (a Docker mount path it
   does not name, a free-navigation pick elsewhere on the machine) stays
   on the legacy watcher, with the reason logged; this door never answers
   403 for it.
3. **The multipart `/upload/folder` door stays on legacy** (`V2_NONE`).
   Its files live in object storage; the file lane reads a server-local
   tree, and materialising uploads to disk for a one-shot dataset buys
   nothing the legacy lane does not already do. Revisit if the legacy
   pipeline is retired.
4. **RTF** is converted with striprtf, as on legacy (it was delivered as
   raw markup).

The way back is the existing knob: `LATENTLAB_DEFAULT_ENGINE=legacy` (or
the admin AI Setting, or a user's `engine=legacy` pin) keeps both folder
doors on the 12-step pipeline. Existing datasets keep their engine.

What a platform deployment gives up on these two doors relative to legacy:
text-preview tiles, tiles for Office documents, parser-extracted images
from inside documents, layout-aware parsing of PDFs that have a text
layer, and — where no image lane exists — image files (skipped, counted).
This phase landed before the lanes had been run in a packaged desktop
build or against a live parser service; the tests stub those.

A source whose items are not plain files reads them itself: ADR-082 (Apple
Mail) adds a `materialize_delivery` hook on the adapter that the file
lane calls first, and makes a relinked (renamed) item take the delivery's
metadata.

## Consequences

- A filescape landscape of documents has points, colours by file type and
  filters by folder, extension and size. Existing landscapes get there
  with Reprocess.
- Document text with a text layer is extracted without layout analysis:
  multi-column PDFs read in PDFium's order, tables flatten.
- Parsed text lives in the job table (the parse job's result), as inline
  parts already do in job payloads. Job rows are not pruned today except
  with their dataset; a future pruner must keep a finished parse row until
  its chunk job has run (a chunk job that finds no text skips softly, and
  Reprocess re-parses).
- A full re-read costs one read (and one extraction) per file; nothing is
  re-embedded unless its text changed.

## Tests

`tests/test_v2_file_lane.py` (pure: extractors, deliveries, metadata, skip
reasons, raw deliveries, the parser backend), `tests/test_redesign_p2_doors.py::
test_folder_door_documents_metadata_and_full_reread` and
`::test_folder_door_parser_lane_soft_failure_and_recovery` and
`::test_folder_door_image_files_embed_and_get_tile_sources` (pgvector
Postgres), the paired-lane cases in `tests/test_media_lane.py` and
`tests/test_redesign_p2_doors.py`, the local-file cases in
`tests/test_thumbnails_v2_job.py`,
the folder-source and live-folder cases in `tests/test_default_engine.py`
and `tests/test_default_engine_doors.py`,
`tests/test_v2_viewer_parity.py::test_live_folder_door_creates_a_v2_folder_source_and_enqueues_its_sync`.

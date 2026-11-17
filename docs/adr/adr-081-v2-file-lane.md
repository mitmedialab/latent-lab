# ADR-081: The v2 file lane (documents and per-file metadata for folder sources)

**Status:** Accepted (phase 1 landed; phases 2–4 planned)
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

| Capability | Legacy folder lanes | v2 folder source before this ADR | After phase 1 |
|---|---|---|---|
| Plain text / code | read directly | read (≤ 2 MiB, UTF-8) | unchanged |
| PDF | parser service, or pypdfium2 text | **skipped** (not UTF-8) | text layer via pypdfium2 |
| DOCX / PPTX / XLSX | parser service | **skipped** | text via the standard library |
| Scanned PDF, `.doc` / `.ppt` / `.xls` | parser service (OCR / docling) | skipped | skipped, counted by reason (phase 2) |
| Images | vision embed or parser caption | skipped | skipped, counted by reason (phase 3) |
| `group` (colour by file type) | MIME type | **none**: no metadata, and the door's `source` row had no field map | MIME type |
| Other metadata | none | none | `folder`, `top_folder`, `extension`, `size_bytes`, `parser`, `pages` |
| Date | mtime / frontmatter | mtime / frontmatter (ADR-078 phase F) | unchanged |
| Link to the file | `file://` + download endpoint | `file://` + download endpoint | unchanged |
| Tiles (PDF page, image) | step 9 | none (`thumbnails_v2` fetches http(s) only) | none (phase 3) |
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

### Later phases

- **Phase 2 — the parser at the `parse` step.** Scanned PDFs, legacy
  Office formats and layout-aware parsing go through the OCR parser
  service as per-item `parse` jobs on a `raw_ref` delivery (content hash =
  file bytes), with the parsed text stored (`item_version.parsed_ref`,
  `parser_id`) for the `chunk` step. Per item, so it is parallel,
  retriable and visible in the progress ladder; never inside
  `source_sync`.
- **Phase 3 — images and tiles.** Image files as media parts with a local
  ref (`fetch_media(allow_local=True)`, allowed only for refs under the
  dataset's own source root), embedded by the ADR-080 lanes;
  `thumbnails_v2` renders tiles for local images and PDF first pages
  (`render_pdf_page`).
- **Phase 4 — the default.** Flip the `folder` row to `V2_DEFAULT`, route
  `POST /create-live-dataset` through the v2 folder source, and decide the
  multipart `/upload/folder` door (object-storage refs through the same
  lane).

## Consequences

- A filescape landscape of documents has points, colours by file type and
  filters by folder, extension and size. Existing landscapes get there
  with Reprocess.
- Document text is extracted without layout analysis: multi-column PDFs
  read in PDFium's order, tables flatten. Phase 2 is the answer where that
  matters.
- A full re-read costs one read (and one extraction) per file; nothing is
  re-embedded unless its text changed.

## Tests

`tests/test_v2_file_lane.py` (pure: extractors, deliveries, metadata, skip
reasons), `tests/test_redesign_p2_doors.py::
test_folder_door_documents_metadata_and_full_reread` (pgvector Postgres),
the folder-source cases in `tests/test_default_engine.py` and
`tests/test_default_engine_doors.py`.

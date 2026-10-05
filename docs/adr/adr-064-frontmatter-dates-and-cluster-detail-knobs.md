# ADR-064: Frontmatter article dating + per-dataset cluster-detail knobs

**Status:** Accepted
**Date:** 2026-07-15
**Builds on:** ADR-046 (HDBSCAN top-down hierarchical topics), ADR-056
(per-user settings), ADR-059 (owner-controlled per-dataset knobs)

## Context

Two requests came in against a real corpus — a weekly newsletter from
the 1970s that was OCR'd into one Markdown file per article, each with
YAML frontmatter (`issue_date: September 21, 1975`, `article_title`,
`source_pages`, …).

1. **Wrong dates.** Every article was dated by the file's modification
   time, not the real publication date. `get_data_from_folder` sets an
   item's `created` from `os.stat(...).st_mtime`
   (`processing_server/utils/data.py`), and the folder pipeline's date
   parser just ISO-parses that mtime
   (`dataset_processor.py`). The `issue_date` sitting in the
   frontmatter was never read — it only ended up embedded in the item
   body text. So a corpus extracted today collapses onto today's date,
   which breaks the timeline view and any date-based pre-processing.

2. **No sub-clusters on zoom.** The owner saw "three real clusters"
   and expected zooming into one of them to
   reveal finer topical sub-clusters. Recursive sub-clustering already
   exists — `run_hierarchical_hdbscan` (`utils/clustering.py`) is wired
   into the pipeline for **top-down + HDBSCAN** and rendered on zoom
   via each label's `hierarchy_level`. But the knobs that decide
   whether a small dataset sub-divides at all
   (`topdown_hierarchy_depth`, `topdown_min_subcluster_size`,
   `cluster_selection_method`) were only exposed at the deployment /
   per-user default tier (homescreen AI Settings). Changing those does
   **not** retroactively re-cluster an existing dataset — its
   `dataset.settings` were snapshotted at creation — so there was no
   way to tune sub-clustering for an already-uploaded dataset short of
   editing the DB.

Neither is a new subsystem; both are "surface an existing capability
at the per-dataset tier" changes, in the shape of ADR-059.

### Why sub-clusters don't appear on a small dataset

`compute_hierarchy_depth(n) = min(4, max(1, floor(log10(n))))`, so a
dataset needs ~100 items before *any* second level is attempted, and a
parent cluster needs `topdown_min_subcluster_size` (default 20) members
before it is split at all. For a single newsletter issue (14 articles)
this correctly yields one flat level; for the larger multi-issue
corpus, forcing a depth and lowering the min-subcluster size is exactly
the tuning the owner needs.

## Decision

### 1. Frontmatter article dating (default on)

Reading a date from YAML frontmatter is a near-universal convention for
Markdown corpora (Jekyll, Hugo, Gatsby, Obsidian, 11ty, …); mtime is the
accidental proxy. So this is **on by default**, not an opt-in knob. The
setting `date_frontmatter_key` (`PipelineSettings`, mirrored in the
vendored MCP copy) tunes it:

- unset / empty / `auto` → **default**: try a standard candidate set
  (`date`, `issue_date`, `published`, `publish_date`,
  `publication_date`, `article_date`, `pubdate`, `created`,
  `created_at`, `timestamp`),
- a key such as `issue_date`, or a comma/whitespace list tried in order
  → override the candidate set,
- `off` / `none` / `mtime` → force the legacy file-mtime behaviour.

It is safe as a default because it only fires when a text file actually
has a leading `---` … `---` block containing a recognized date key;
anything else (PDFs, images, code, prose without frontmatter) falls back
to mtime unchanged. The read is bounded to the first 8 KB of text-
extension files, read off disk directly for local items.

During folder / live-folder ingest, after `raw_data` is built (both the
local live-folder path and the cloud folder-upload path),
`_apply_frontmatter_dates` reads each **text** item's leading
`---` … `---` YAML frontmatter and, when a candidate key holds a
parseable date, overrides `created` with it (normalized to
`YYYY-MM-DDTHH:MM:SS` so it round-trips through the existing folder
date parser). mtime remains the fallback.

Design points:

- **Single injection point.** Overriding `created` once, at `raw_data`
  build time, means the corrected date flows unchanged through every
  downstream branch (OCR parser, image-split, all legacy handlers) —
  they all copy `item["created"]` into the cleaned item's `date`.
- **Both storage backends.** `_get_item_bytes(item)` abstracts local
  `path` vs cloud `cloud_key`, so one pass covers folder uploads and
  live folders.
- **Bounded cost.** Only extensions in `_FRONTMATTER_TEXT_EXTENSIONS`
  are considered, files over 2 MB are skipped, and only the first 8 KB
  is decoded. The extra byte read happens only for opted-in text files.
- **Pure logic is isolated + tested.** Parsing, key resolution and date
  normalization live in the dependency-light `utils/frontmatter.py`
  (stdlib at import time; `dateutil` imported lazily), unit-tested in
  `tests/test_frontmatter_dates.py`. The frontmatter reader is a
  deliberate top-level-scalar scanner, not a full `yaml.safe_load`, so
  a complex document body can never be mis-parsed into a date.

### 2. Per-dataset cluster-detail knobs in the Settings drawer

The existing `PATCH /dataset/{id}/settings` already merges arbitrary
keys into `dataset.settings`, and the pipeline already reads
`topdown_hierarchy_depth` / `topdown_min_subcluster_size` /
`cluster_selection_method` from there — so no backend change was
required to *apply* them per dataset. What was missing was
discoverability. The Settings drawer (`client/src/components/Settings`)
now:

- loads `dataset.settings` for all datasets (not just live folders),
- shows a **Cluster Detail** section (when the dataset has HDBSCAN
  clusters) with hierarchy-depth, min-sub-cluster-size and
  selection-method controls that PATCH `dataset.settings`, and
- shows an **Article Dates** section (folder / live-folder) exposing
  `date_frontmatter_key`,

each with a **Reprocess** button and a note that changes apply on the
next reprocess. This brings the per-dataset tier to parity with the
homescreen AI Settings modal, which already exposed these knobs as
deployment/user defaults.

`date_frontmatter_key` is also threaded into the system-settings
snapshot (`get_pipeline_settings`) and the `/system-settings`
GET/allowlist so it can be a deployment default, consistent with the
other pipeline knobs.

## Consequences

- **New / re-ingested datasets date themselves correctly with zero
  config** — a Markdown corpus with `date:`/`issue_date:` frontmatter
  gets real dates on first ingest.
- **Dates are written at ingest, and a `Reprocess` does NOT rewrite
  them.** `reprocess` recomputes the *derived* layers (reducers,
  reduced_objects, cluster labels, topics) but there is no wipe of the
  base `objects` table, and the object writer is built for incremental
  new-file adds, not in-place re-dating. So an *existing* dataset (whose
  objects already carry mtime dates) is only re-dated by re-ingesting
  the data — i.e. a fresh upload, which now "just works" thanks to the
  default. A dedicated re-date-on-reprocess path (wipe + rebuild the
  objects table) is deliberately left out of scope; if it becomes a
  common ask it's a follow-up. The tuning knobs in §2, by contrast,
  live in those derived layers, so they *do* take effect on Reprocess.
- Owners can tune sub-cluster depth on an existing dataset from the UI
  without recreating it. A larger corpus can be pushed to a forced depth
  with a lower min-sub-cluster size so a broad cluster reveals topical
  sub-clusters on zoom.
- Every folder / live-folder ingest now reads the first ≤ 8 KB of each
  text-extension file (`.md/.markdown/.mdx/.txt/.rst/.html/.htm`) to
  sniff frontmatter — local items read the head off disk, cloud items
  fetch the (small) object. Negligible for typical corpora; code repos
  are unaffected since source extensions aren't in the text set. Set
  `date_frontmatter_key=off` to skip it entirely.
- The frontmatter body text is still embedded as-is (frontmatter is not
  stripped from the embedding input). Out of scope here; revisit if the
  frontmatter noticeably skews embeddings.

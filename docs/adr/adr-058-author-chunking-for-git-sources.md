# ADR-058: Author-level chunking for git-sourced datasets

**Status:** Accepted
**Date:** 2026-05-15
**Builds on:** ADR-052 (URL live folder sync), ADR-056 (per-user settings)

## Context

Git-sourced datasets (`source_type="git"`, ADR-052) today produce one
`Object` row per file in the cloned working tree. The only git-aware
enrichment is a `github.com/.../blob/<ref>/<rel>` link returned by
`GitSourceAdapter.link_for`. There is no record of *who wrote what*.
Two natural attribution strategies fail or under-deliver:

- **Per-file last-touch** (`git log -1 -- <path>`) — collapses an
  entire file's history to whoever made the last commit, even if that
  commit was a whitespace fix. A repo where every file was recently
  re-formatted reports a single "author" across the whole map.
- **Per-file `git blame` summary as a single column** — a "primary
  author" string would let us color by author, but the file would
  still be one point. We lose the granular truth that a file written
  by Person A often contains a 30-line region by Person B; that
  region's text is conceptually a different thing than the
  surrounding code.

LatentLab's value here is "show me contributors' work clustered by
what kind of code they write." That requires per-region granularity
in the embedding space, not a per-file aggregate.

The pipeline already supports one-source-file-to-many-objects: PDFs
emit a `TextChunkRecord` per page and each chunk becomes its own
`Object` (`ocr_parser_service/parser.py:240`,
`processing_server/utils/data.py:1340`). Sister chunks share the same
`Object.sisters` integer for UI grouping. Each chunk gets its own
embedding (`Object.embedding`). Per-dataset settings flags
(`include_images`, `topic_mode`, `clustering_method`) live in
`PipelineSettings` (`shared/ai_client/settings_schema.py`) and
snapshot into `dataset.settings` at first ingest.

Author-level chunking is a natural extension of that pattern, not a
new mechanism.

A second observation: the dataset metadata table
(`metadata-table-{dataset_id}`, `shared/database/database.py:366`) is
**dynamic** — its columns come from whatever keys ingest items emit.
`GET /dataset/{id}/metadata` (`app_server/main.py:1660`) introspects
that table at request time and classifies each column as numeric or
categorical. The visualizer's color-by dropdown and the
`MetadataFilters` panel both consume this without any hardcoded
field list. New metadata fields appear in the UI automatically.

This means author-region attribution does **not** require new
columns on `Object`. The chunker emits items whose metadata dicts
include `author_name`, `author_email`, `commit_sha`, `commit_date`,
`chunk_start_line`, `chunk_end_line`; the existing metadata-table
machinery exposes them; existing UI surfaces pick them up. The
schema change required is zero.

## Decision

Add an `"author"` strategy to a new
`PipelineSettings.code_chunking_method` setting. When set on a git-
sourced dataset, the processing server runs `git blame` on each
processable file in the working tree, groups contiguous same-author
lines into regions, and emits one ingest item per region. Each item
carries the region's text (the joined lines) and a metadata dict
that becomes columns in the dataset's dynamic metadata table.

Default remains `"none"` — existing git datasets keep their
one-object-per-file shape.

### Settings shape

```python
# shared/ai_client/settings_schema.py
class PipelineSettings:
    ...
    code_chunking_method: Optional[Literal["none", "author"]] = None
    code_chunking_min_region_lines: Optional[int] = 5  # noise floor
    code_chunking_ignore_whitespace: Optional[bool] = True
```

`None` and `"none"` both mean "off." A new checkbox on the live URL
upload form ("Split files by author region") writes
`code_chunking_method="author"` into the request's `settings` block.

### The blame-based chunker

A new module `processing_server/utils/git_chunker.py`:

```python
def author_chunks_for_file(
    work_tree: str,
    rel_path: str,
    *,
    min_region_lines: int = 5,
    ignore_whitespace: bool = True,
    mailmap: bool = True,
) -> list[AuthorChunk]:
    ...
```

Each `AuthorChunk` has:

```python
@dataclass
class AuthorChunk:
    text: str
    author_name: str
    author_email: str
    commit_sha: str
    commit_date: str       # ISO-8601
    chunk_start_line: int  # 1-indexed, inclusive
    chunk_end_line: int    # 1-indexed, inclusive
```

The function shells out to:

```
git blame --porcelain -w -M -C --mailmap <rel>
```

`-w` ignores whitespace-only changes (a Prettier run does not
reassign blame). `-M` detects moved lines within a file. `-C`
detects moves between files. `--mailmap` honors a repo-root
`.mailmap` so the same person committing as two emails collapses to
one identity.

The porcelain output is parsed into per-line `(author_email,
author_name, commit_sha, commit_date)` tuples, then collapsed into
maximal contiguous runs of the same author.

A min-region-size pass merges runs shorter than
`code_chunking_min_region_lines` into the adjacent region whose
author owns more lines on either side. This absorbs noise like
"Person B fixed a single typo inside Person A's 200-line function"
which would otherwise produce three meaningless chunks.

If a repo ships a `.git-blame-ignore-revs` at its root, the chunker
passes `--ignore-revs-file=.git-blame-ignore-revs` to blame so the
repo can declare its own noise commits.

### Wiring into the pipeline

`get_data_from_folder` (`processing_server/utils/data.py:882`) already
treats live-folder datasets uniformly. We add a branch in that
function (or a thin pre-processor): when the dataset is git-sourced
**and** `dataset.settings.get("code_chunking_method") == "author"`,
the per-file loop expands to per-chunk:

```python
if is_git_with_author_chunking(dataset):
    chunks = author_chunks_for_file(work_tree, rel, ...)
    for c in chunks:
        raw_data.append({
            "name": basename,
            "type": file_type,
            "created": c.commit_date,        # use the commit date,
                                              # not the clone mtime
            "path": full_path,                # for lazy byte access
            "size_bytes": len(c.text.encode()),
            "text_override": c.text,          # see below
            "metadata": {
                "author_name": c.author_name,
                "author_email": c.author_email,
                "commit_sha": c.commit_sha,
                "commit_date": c.commit_date,
                "chunk_start_line": c.chunk_start_line,
                "chunk_end_line": c.chunk_end_line,
                "source_file": rel,
            },
        })
```

`text_override` is the new field — the chunker has already extracted
the region's text, so downstream converters should use it instead of
re-reading the whole file. For non-chunked datasets `text_override`
is absent and behavior is unchanged.

`create_converted_data`
(`processing_server/utils/data.py:1340`) already iterates over a
`text_chunks` list when an item has one. We extend it to also accept a
single `text_override`, or — cleaner — we synthesize a one-element
`text_chunks` list per author region so the existing chunk loop
handles author regions and PDF pages through one code path.

### Metadata-table integration (the cheap part)

Because `create_metadata_table` builds columns from `column_types`
derived from item metadata, the keys above become columns in
`metadata-table-{dataset_id}` on first ingest. The
`/dataset/{id}/metadata` endpoint then classifies them:

| Field | Classification | UI surface |
|---|---|---|
| `author_email` | categorical | Color-by dropdown, filter dropdown |
| `author_name` | categorical | (same) |
| `commit_sha` | categorical | Inspector tooltip (high-cardinality; filter only) |
| `commit_date` | numeric (Unix timestamp on parse) | Color-by gradient, range filter |
| `chunk_start_line` | numeric | Inspector tooltip |
| `chunk_end_line` | numeric | Inspector tooltip |
| `source_file` | categorical | Filter dropdown ("show only files matching") |

No new client code paths required.

### Deep clone

`git_sync.py:328` does `git clone --depth=1`. Blame on a depth-1 clone
attributes everything to the most recent commit — the feature would
silently produce useless output. Two options:

1. Drop `--depth=1` for all git sources.
2. Drop `--depth=1` only when
   `code_chunking_method == "author"` is set, and run `git fetch
   --unshallow` lazily on the first sync that observes the flag.

We pick (2). Datasets that opt out of author chunking pay nothing.
Datasets that opt in pay one larger clone, then incremental fetches
behave as before. The clone-time delta for this repository itself is
roughly 50–200 MB on disk and 10–30 s of wall time on a warm
network — acceptable.

### Incremental sync

On a `fetch_changes` tick, only the change-set's `new_files +
modified_files` need re-chunking. Deleted files have their objects
removed via the existing path. The chunker is invoked file-by-file,
so the incremental cost scales with the diff, not the repo.

A subtle case: a file unchanged at the byte level but whose blame
changed (e.g. a rebase squashed two of its commits into one
amended by Person B) — the new HEAD's blame differs from the
previous HEAD's blame. We accept this edge case as "blame changes
that don't touch a file's bytes are not detected"; the next sync
that does touch the file picks them up. Forcing a full re-blame on
every poll would be wasteful for what is effectively a git-history
edit; deployments that need it can hit `/dataset/{id}/reprocess`.

### Mailmap UX hint

On first sync, if the working tree's git log produces ≥3 distinct
`(author_name, author_email)` pairs where one name maps to ≥2 emails
and the repo has **no** `.mailmap` at root, emit one info-level log
line: `git_chunker[<id>]: <name> commits under N email aliases; add a
.mailmap to merge them.` Pure operator hint — no behavior change, no
nag in the UI.

### Embedding cost

A file with N author regions yields N embeddings. Empirically a code
repo of ~1k files at 2–4 authors per file produces 2–4× more objects
than per-file ingest. The embedding call is the dominant cost, so
ingest time roughly 2–4×. For OpenAI embeddings at current pricing
this is a few cents per repo. Documented in the upload form's helper
text.

### Backfill story

For a dataset already ingested with `code_chunking_method="none"` (or
the implicit pre-feature default):

1. **Reprocess endpoint** (`POST /dataset/{id}/reprocess`) — works
   today. Wipes objects and re-runs the full pipeline including the
   new chunker. Heaviest, simplest.
2. **Targeted backfill script** —
   `processing_server/backfill_git_chunks.py <dataset_id>`. Re-runs
   only the chunker + embed + store steps. Skips UMAP reducer
   rebuild (it'll auto-rebuild on the next normal sync). Cheaper than
   full reprocess; still pays the embedding cost because chunks have
   different text than the original whole-file objects.

Both flows require the same `code_chunking_method="author"` setting
to be present; the backfill script writes it into `dataset.settings`
if absent.

## Non-goals

- **Per-line points.** Tempting (true line-by-line attribution) but
  inflates object count by 100–1000× per file. Out of scope; if we
  need this later it can be a third `code_chunking_method` value.
- **Cross-repo author identity matching.** Mailmap handles
  intra-repo aliasing. Linking the same person across repos is a
  separate problem (probably solved by a normalized contributor
  registry someday).
- **Live blame for push-mode sources** (ADR-053). Push-mode
  sources don't have a git history; this feature is git-pull only.
- **GitHub API-based attribution.** Blame on the local clone is
  faster, works offline, and doesn't burn API rate. Stick with
  local blame.
- **Re-blaming on every poll** to catch history-rewrites that don't
  touch a file's bytes. See "Incremental sync" above.

## Resolved during review

1. **Default `min_region_lines = 5`.** Worth A/B-ing later if it
   misclassifies; not blocking v1.
2. **No tuning knobs in the upload form** for v1.
   `min_region_lines`, `ignore_whitespace`, and the mailmap toggle
   live as `PipelineSettings` defaults editable via
   `dataset.settings`. Promote to UI controls only if users start
   reaching for the JSON regularly.
3. **Binary files** are filtered by the existing `is_processable`
   extension allowlist before the chunker sees them. Restate in the
   chunker's docstring.
4. **Deep-link to line range** lands in the same commit that emits
   author chunks: `GitSourceAdapter.link_for` gains optional
   `start_line` / `end_line` kwargs and appends `#L<s>-L<e>`. Item
   metadata already carries the lines.
5. **`source_ref` changes** trigger a full re-chunk + re-embed via
   the existing "all files modified" path. Acceptable cost; no
   special case needed.

## Implementation outline

In rough commit order:

1. **`PipelineSettings.code_chunking_method`** + secret-keys
   declaration (none of these are secrets) + defaults.
2. **`processing_server/utils/git_chunker.py`** — blame parser,
   region collapser, min-region pass. Unit tests against a small
   fixture repo (one commit, two authors, a mailmap, an ignore-revs).
3. **`get_data_from_folder` branch** — when the flag is on, expand
   per-file into per-chunk items with metadata dicts.
4. **`create_converted_data` adapter** — accept author-chunk items
   via the existing `text_chunks` path (or a thin `text_override`
   shortcut, decided during implementation).
5. **`git_sync.py`** — when the dataset has the flag set, skip
   `--depth=1`. Lazy unshallow if a depth-1 clone already exists.
6. **`GitSourceAdapter.link_for(item_id, start_line=None,
   end_line=None)`** — append `#L<s>-L<e>` when present.
7. **Upload form checkbox + helper text + cost warning.**
8. **`backfill_git_chunks.py`** + Makefile target.
9. **Docs**: update CLAUDE.md's "Processing Pipeline" section with
   a one-paragraph note that step 5 (embeddings) can be preceded by
   per-source chunking when `code_chunking_method` is set.

No database migration is required.

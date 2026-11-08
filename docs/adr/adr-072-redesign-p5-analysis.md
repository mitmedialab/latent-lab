# ADR-072: Backend Redesign — P5 analysis plane (topics, harmonization, generations)

**Status:** Accepted
**Date:** 2026-08-13
**Relates to:** ADR-068..071, spec §5/§7, owner decisions D15–D28 (all §7.7 and §12 questions resolved 2026-08-13)

## Context

Phases 0–4 delivered ingest, serving, and migration. This phase delivers the
vision's analysis story on the v2 engine: the unified topic system with LLM
harmonization, mid-dimensional clustering, the persisted depth tree, and
generational layout refits with explicit promotion.

## Decisions

### Unified topic schema (spec §5.3)

Migration `e3f4a5b6c7d8`: `topic_set` (per-producer generations),
`topic_node` (canonical topics + depth tree; the spec's `topic`, renamed
because the legacy schema owns that table name while both engines
coexist), `topic_member`, and `item_topic_extraction` (a content-keyed
raw-extraction cache: the expensive LLM call re-runs only when an item's
content hash changes; full rebuilds re-harmonize from cache).

Bottom-up, top-down, and user topics are three producers of one schema.
A producer's rebuild retires ONLY its own sets — the legacy bug where
re-running one mode nuked the other's labels is structurally gone.
**D15**: LLM-asserted membership (`provenance='llm'`) is canonical for
counts and highlighting; nearest-centroid assignment is stored as
`provenance='assign'` and never masquerades as it (the grid view that
motivated argmax is demoted to a secondary, exploratory feature — D19).

### Bottom-up extraction + harmonization (spec §7, `topics_update`/`topics_rebuild`)

- **Extraction** (D16/D17/D20): token-budgeted representation (title +
  lead + per-chunk samples, ~1.5k tokens — the 300-char truncation was
  prototype residue), 1–5 topics with a soft target of 3, JSON output,
  punctuation preserved in storage (`covid-19`, `c++`); normalization
  happens at match time. An empty extraction is an explicit `no_topics`
  marker in the cache — extracted, nothing found, never retried.
- **H1 alias match**: casefold/whitespace/plural fold; hits attach with
  no LLM and no embedding call — the stream fast path whose hit-rate
  rises over a stream's life.
- **H2 embedding blocking**: unmatched raw topics embed in the dataset's
  frozen space; candidate groups = cosine ≥ 0.80 against existing
  canonicals and each other, OR lexical near-match; connected
  components. Long-tail rule: a topic seen once may JOIN a group but
  never initiates one.
- **H3 LLM canonicalization** (D18): one batched, temperature-0 call per
  group; the LLM merges ONLY near-synonyms/abbreviations
  ("ai" ≡ "artificial intelligence") and REJECTS siblings ("machine
  learning" never absorbs "deep learning" — they meet in the depth
  tree). Blocking is recall; the LLM is precision.
- **H4 apply**: members remap transactionally; merged raw strings append
  to `aliases` (the convergence memory); the canonical embedding is the
  **re-embedded canonical name** (D21); `member_count`/spans/anchors
  (member median in the promoted projection, ADR-066 discipline) and
  `rank` (raw member count, D22 — long-tail topics survive as low-rank
  rows with the count on the wire) recompute.
- **Fixpoint** (§7.3, pinned by test): re-running over an already-
  harmonized set makes zero extraction calls, zero canonicalization
  calls, zero changes.
- **Cadence** (D23): incremental attach per batch; full re-harmonization
  (which catches two canonicals converging over time) bundles with
  generation refits only.

### Top-down producer (`topics_top_down`, D9 revised)

**As first shipped** the producer was a dependency-light placeholder —
PCA to 30 dims, k-means with k = min(50, √(n/2)), the first eight members
of each cluster by id as the sample, titles only, one generic prompt, and
a `" (2)"` suffix on a duplicate answer — and ADR-078 moved the deployment
default to v2 on ingest and viewer parity alone, so the first real maps
came up with 19 of 50 clusters named "the daily show segments (n)".
The producer now has parity with the legacy stage
(`processing_server/dataset_processor.py` + `utils/topics_topdown.py`):

- **Clustering** follows the dataset's knobs by the legacy precedence
  (dataset tier → AI Settings → defaults; `resolve_topdown_settings`):
  `clustering_methods` / `clustering_method` (HDBSCAN when listed and
  importable, else k-means), `hdbscan_min_cluster_size_pct` (pct of n,
  floored at 5, capped at 50), `hdbscan_min_samples`,
  `cluster_selection_method`, `kmeans_k` (`auto` = silhouette over
  2–10); an explicit `kmeans_n_clusters` forces k-means. HDBSCAN noise
  joins its nearest cluster so every item is coloured and counted.
- **Clustering space** (`topdown_cluster_space`: `auto` / `layout` /
  `mid_dim`). D9 said "never in 2D"; the legacy stage clustered the
  rendered UMAP layout, which is why its labels named the islands the
  viewer saw. Auto now clusters the promoted layout when it is UMAP and
  the mid-dimensional PCA otherwise (a 2D PCA has no islands to find).
- **Hierarchy**: HDBSCAN clusters are sub-clustered recursively
  (`topdown_hierarchy_depth`, auto = min(4, floor(log10 n));
  `topdown_min_subcluster_size`; a sub-blob too small to be a cluster of
  the whole map becomes one inside its island, where the percentage is of
  the island). The tree persists as `topic_node` rows with the COARSEST
  layer at the highest `level` and the finest at level 0, every node
  carrying its complete membership (a parent's is the union of its
  children's plus what no sub-cluster took). The serving layer colours by
  the coarsest layer (`cluster_assignments`), lists it in `/topics`
  (`_label_level`), and serves the finer layers as zoom-band labels in
  `/cluster-labels` with the legacy inverted `hierarchy_level`.
- **Labels**: the `topdown_sample_size` members nearest the raw-space
  centroid, each as title + up to 500 chars of body lead (the first text
  chunk that is not the title itself — the CSV door makes the title column
  chunk 0); the shared title boilerplate (`title_boilerplate`, a segment
  ≥ 40 % of multi-segment titles carry, "| The Daily Show") is stripped;
  the dataset's description frames the prompt and the model is told not
  to name the collection; the labels already given are listed and a
  duplicate or word-overlapping (Jaccard ≥ 0.5) answer is re-prompted
  twice; only an exact collision that survives takes a `unique_label`
  suffix. `_llm_label_cluster(samples, context)` is the seam (a
  one-argument monkeypatch still works).
- **Streaming assign** descends the hierarchy: a later item joins the
  nearest coarsest node, then the nearest child, and so on.

Anchors are member medians in the promoted layout; membership is
`provenance='assign'`. Built when the dataset's resolved topic modes
include `top_down`.

### Persisted depth tree (§7.5, D24)

After harmonization, leaves cluster level-by-level (deterministic
k-means over canonical embeddings, branching 8) with LLM-labeled internal
nodes, persisted as `parent_id`/`level`. Complete by construction —
nothing is discarded (the request-time 8×8 hack silently dropped every
topic beyond 64). The server ships the whole tree
(`GET /v2/dataset/{id}/topics/tree`); mapping zoom bands to levels is the
frontend's call (D24 put it on the next-steps list).

### Generations, drift, promotion, retention (§5.2)

- `project_refit` builds generation N+1 alongside the promoted one and
  **Procrustes-aligns** its 2D frame to it over shared units
  (rotation/reflection + translation via SVD; the alignment folds into
  the persisted model, so incremental transforms keep producing
  frame-aligned coordinates). Drift metrics (`shared_units`,
  `mean_displacement`, `new_unit_fraction`) persist on the row.
- **Drift trigger**: each sync compares active items against the
  promoted fit's `fitted_units`; past
  `LATENTLAB_REFIT_DRIFT_FRACTION` (default 0.5) a refit builds — with
  the topic rebuild chained (D23) — but does NOT promote.
- **Promotion is explicit** (D26): `POST
  /v2/dataset/{id}/projection/{pid}/promote` (owner-only), with
  `settings.auto_promote` as the per-dataset headless opt-in.
  `GET /v2/dataset/{id}/projections` lists generations with drift so
  owners can judge a refit before switching.
- **Retention** (D25): on promotion, ready generations beyond the newest
  `LATENTLAB_GENERATION_RETENTION` (default 2) or older than
  `LATENTLAB_GENERATION_RETENTION_DAYS` (default 90) retire and drop
  their point sets (rows kept for lineage).

### Serving

The legacy `/topics` endpoints (slug + id) serve the unified system for
v2 datasets in the legacy wire shape — `extraction_method` carries the
producer so the client's Labelling Method toggle works unchanged — plus
`member_count`, which the legacy pipeline computed and never served.
Topic wire ids ride the same `+10¹²` bridge as items.

### Wiring

`schedule_batch_followups` now enqueues the dataset's `topic_mode`
producer after projection (bottom-up incrementally per batch; top-down
once per fitted layout), gated on the item DAG + projection so
extraction sees chunks and anchoring sees points. The CSV door,
live sync, re-ingest, and migration all route through it — migrated
datasets get their analysis regenerated (D4) by construction.

### Post-review: a failed topic build must stay recoverable

A production CSV dataset (1,081 items, repetitive "<episode> · <time>"
titles) reached `complete` with no labels and a grey "Color by: Cluster"
map. Four defects compounded:

1. **Duplicate cluster labels aborted the build.** The LLM labels one
   cluster at a time and sees nothing of its siblings, so two clusters
   came back as "daily show segments" and the insert hit
   `uq_topic_canonical`. Every producer now passes labels through
   `shared/analysis/topic_labels.unique_label` (collision → " (2)",
   " (3)", …, kept within 80 chars; blank → a per-cluster fallback), and
   the top-down prompt carries each sample's lead text beside its title
   (`_lead_texts`), so labels depend on more than the title column.
2. **The partial set was left behind, with no record of why.**
   `shared/analysis/topic_sets.abandon_topic_set` is the one failure
   path for `topics_top_down` and `topics_rebuild`: roll back, drop the
   set's committed nodes, park the set as `failed` with the error in
   `params.error`. Serving reads only `ready` sets; the next successful
   build is still numbered off the last READY generation.
3. **`/reprocess` could not recover it.** The reingest replayed unchanged
   content, nothing was "touched", so `schedule_batch_followups` never
   enqueued a topic job and `finalize_ingest` flipped the dataset to
   `complete`. `schedule_missing_topic_sets` now enqueues a full build
   for every selected producer that has no `ready` set (when the dataset
   has items), gated like the rest, and finalize waits on it; both
   `schedule_batch_followups` and the no-retained-batches refit branch of
   `/reprocess` call it. Idempotent: a ready set means no work.
4. **"Complete" hid the gap.** `serving_v2.get_progress` answers a
   complete dataset without its topic set(s) with `Complete, but no
   top-down topics were built (topics_top_down failed: …); reprocess the
   dataset to rebuild them` plus a `warnings` list; a one-item dataset
   (nothing to cluster) is not warned about.

Tests: `tests/test_topic_labels.py` (pure), `tests/test_topics_recovery.py`
(pgvector Postgres: duplicate and blank labels, failed-build parking for
both producers, the unchanged-replay rescheduling and its idempotence, a
fail-then-recover run through the real queue, tree-label uniqueness, the
progress warning).

## Implementation status

- Landed: the schema, both producers, the depth tree, generational
  refits with promotion / retention, the serving layer, the post-review
  recovery hardening, the parity top-down producer ("D9 revised") and
  UMAP-by-default layouts.
- **Version stamps and the refresh path** (follow-up to the parity work).
  The first v2 datasets were built by the placeholder top-down producer
  (k-means in mid-dim, `params = {"method": "kmeans_mid_dim", …}`, labels
  from the first eight members, no hierarchy) on PCA layouts; nothing on
  those rows said so except the shape of `params`. Every producer now
  stamps what it wrote: `topic_set.params.producer_version`
  (`shared/analysis/versions.TOPIC_PRODUCER_VERSION`, 2; the placeholder
  is implicitly 1) and `projection.params.layout_version`
  (`LAYOUT_VERSION`, 2; unstamped PCA layouts are implicitly 1). Bump a
  constant when a producer's OUTPUT changes in a way existing datasets
  should be rebuilt for.
  `shared/analysis/audit.py` classifies each v2 dataset from those stamps
  and the resolvers (`current`, `stale_layout`, `stale_topics`,
  `missing_producer`, `busy`, `blocked`, `legacy`) with the reasons and
  an estimated chat-call count; `shared/analysis/refresh.py` rebuilds the
  stale ones from the stored vectors through `schedule_analysis_rebuild`
  — the same path as the owner's `/reprocess` without retained batches —
  one dataset at a time, dry run by default, resumable, embeddings never
  touched. Operator entry points: `make audit-analysis`,
  `make refresh-analysis` (runbook §6.4a). The processing server logs one
  boot-time INFO line counting stale datasets; no automatic refresh.
  Live-source datasets are skipped unless asked: their watcher keeps
  syncing, and a batch landing mid-rebuild is placed by the next sync's
  transform rather than by the refit.
- Not yet: user-topic CRUD endpoints (`producer='user'` is schema-ready,
  `protected` honored by harmonization); the D19 cross-dataset
  concepts/topics track.

## Consequences

- The three-store topic split (topic/reduced_topic, cluster_label,
  per-request grid tree) has a successor: one schema, two producers,
  persisted hierarchy, real counts on the wire.
- Streams converge cheaply: day-2 topics H1-match day-1 aliases; the
  expensive calls (extraction per content version, canonicalization per
  novel merge group) amortize toward zero on stable streams.
- Landed since: per-batch nearest-centroid assignment for top-down
  streams (`topics_assign`); UMAP as the quality default — a new fit
  resolves its method through `projection.resolve_projection_method`
  (dataset `projection_method` → AI Settings → `LATENTLAB_PROJECTION_METHOD`
  → UMAP where umap-learn is installed, else PCA), `project_refit` refits
  a UMAP generation as UMAP (Procrustes alignment kept in
  `params["align"]` and applied by `project_transform`), and a refit
  rebuilds EVERY selected topic producer (`resolve_topic_modes`), not the
  one named by the single `topic_mode` key.
- Not yet: user-topic CRUD endpoints (`producer='user'` is schema-ready,
  `protected` honored by harmonization); the D19 cross-dataset
  concepts/topics track (scoped next, per the owner's rider).
- Tests for the parity work: `tests/test_topics_top_down_parity.py`
  (pure: boilerplate, sampling, prompt, re-prompt loop, settings, the
  HDBSCAN hierarchy mechanism, the projection resolver) and
  `tests/test_topics_quality_regression.py` (pgvector Postgres: a
  repetitive-title corpus against a fake chat model that labels from
  what it is shown — distinct body-derived labels, the hierarchy served
  through `serving_v2`, streaming assign descending it).
- Tests: `tests/test_redesign_p5_topics.py` (harmonization merge/veto/
  punctuation/fixpoint/cache, stream increments + retraction, top-down
  scoping, tree completeness, Procrustes refit + retention, drift
  trigger) and the app suite's Phase 5 block (wire shape, tree endpoint,
  promotion ACL + flip).

# ADR-066: Separate bottom-up and top-down topic storage (label/cluster offset fix)

## Status

Accepted — 2026-07-22

## Context

Both topic pipelines write into the same `topic` / `reduced_topic` tables
with no discriminator:

- **Bottom-up** topics (per-item LLM extraction) get their 2D position by
  `UMAP.transform()` of the topic-text embedding
  (`create_topic_id_to_point`) — an out-of-sample projection that can land
  anywhere relative to the point cloud.
- **Top-down** topics (cluster labels) are stored at the 2D centroid of
  their member objects (`add_topdown_reduced_topics_to_database`) — always
  on the cluster mass.

Three compounding defects produced the "labels far outside the clusters,
clicking one highlights points elsewhere" symptom (observed on a
kmeans + both-methods dataset):

1. **No mode tag.** `/dataset/{id}/topics` served the union of both label
   sets, and the client's Labelling Method toggle had nothing to filter
   on. For any dataset without HDBSCAN hierarchy labels, the fallback
   `topics-layer` rendered every reduced topic regardless of mode.
2. **No purge on reprocess.** A full reprocess re-created topics but never
   deleted the previous generation. Worse, the reducer step then
   re-projected the *stale top-down* topics through the new UMAP model
   (their centroid embeddings went through `.transform()`), scattering
   superseded cluster labels — e.g. "unclear theme (14)" — across the map.
   The manual "Re-run UMAP" action had the same effect without any
   reprocess.
3. **Similarity-based cluster naming.** After top-down extraction, the
   per-object cluster topic columns were filled with the most similar of
   the top-10 topics *by association count* — a pool that can contain
   bottom-up topics and can hand an object a different cluster's label,
   desyncing the legend from the on-map labels.

## Decision

1. **`topic.extraction_method` column** (`'bottom_up' | 'top_down'`,
   nullable; migration `2b3c4d5e6f7a`). Writers tag their rows; top-down
   lookups filter on the tag so same-text topics from the two pipelines
   can coexist without cross-capture. The migration backfills existing
   rows: text matches a level-0 `cluster_label` of the same dataset →
   `top_down` (cluster_label only ever holds the current generation),
   else `bottom_up`.
2. **Full-run purge.** `remove_topics_for_full_reprocess` deletes all
   topics, associations and reduced topics of the dataset before a
   non-incremental processing run stores anything.
3. **Positioning discipline.** `create_topic_id_to_point` excludes
   top-down topics from the UMAP-transform path;
   `rebuild_topdown_reduced_topics` re-anchors surviving top-down topics
   at their members' centroid after any reducer retrain (full or
   incremental). The manual UMAP rerun additionally re-anchors
   `cluster_label.centroid_x/y` from stored `member_object_ids`
   (`refresh_cluster_label_anchors`).
4. **Membership-exact cluster naming.**
   `update_cluster_topic_from_membership` writes each object's cluster
   topic from the label of the cluster it actually belongs to; only
   noise/unclustered objects fall back to similarity, and only against
   the current run's labels.
5. **Client filter.** The `/topics` endpoints now serialize
   `extraction_method`; the fallback `topics-layer` renders only the
   active labelling mode's topics. Untagged (legacy) rows match either
   mode, and if a mode has no tagged topics at all the full set is shown
   (preserves single-mode datasets viewed in the other mode). The
   post-processing refresh also propagates refetched topics into the map
   (previously the response was discarded until a page reload).

## Follow-up: timeline filtering and bottom-up anchoring

Separating the modes surfaced two pre-existing asymmetries in the
fallback label layer:

- **Timeline filter used containment semantics** — a label was visible
  only if its whole `[start, end]` span sat inside the timeline window.
  Top-down cluster labels span nearly the entire dataset history, so
  scrubbing the timeline at all hid every one of them while their
  clusters were still rendered. The filter now uses *overlap* semantics
  (start before the window's end, end after the window's start);
  undated labels remain always visible.
- **Bottom-up labels were positioned by `UMAP.transform()` of the
  topic-text embedding** — an out-of-sample phrase projection that can
  land in empty space far from every member (the other two
  implementations of this operation, `shared/processing/main.py` and
  `ReducedTopicTable.create_reduced_topics`, both use member
  positions). `add_reduced_topics_to_database` now anchors bottom-up
  labels on their members' per-axis median (same rationale as
  `compute_label_anchor`), keeping the transform position only as a
  fallback for memberless topics. The writer also skips topics absent
  from the transform map (top-down topics, re-anchored by
  `rebuild_topdown_reduced_topics`) instead of raising.

## Consequences

- Datasets polluted by earlier mixed runs render correctly in Top-Down
  mode once the migration backfill runs; a single Reprocess fully purges
  the stale generations.
- The HDBSCAN hierarchy-label path (ADR-046/062) is unchanged.
- `TopicTable.create_or_update_topic` (user-created topics) leaves the
  tag NULL intentionally — such topics appear in both modes.

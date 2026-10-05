# ADR-062: Topic-label Lineage Filtering + Selection Enabled by Default

## Status
Accepted

## Date
2026-06-15

## Context

The map renders clickable topic labels. Two rendering paths exist
(`client/src/components/Visualization/index.tsx`, the `topicsLayer` memo):

1. **Flat / legacy topics** (`Topic` model, `/dataset/{id}/topics`) — used
   when not in HDBSCAN top-down mode. These have no hierarchy.
2. **HDBSCAN hierarchy labels** (`ClusterLabel` model,
   `/dataset/{id}/cluster-labels`, ADR-046) — one `TextLayer` per
   `hierarchy_level`, each `FormattedTopic.topic_id` carrying a
   `ClusterLabel.id`. This is the **default** view
   (`clusteringViewMethod = 'hdbscan'`, `labellingMethod = 'top_down'`).

Clicking a topic label already subsets the **points / point-labels /
thumbnails**: the handler reads the clicked label's `member_object_ids` and
toggles them into `selectedObjectIds`, which the scatter/thumbnail layers use
as their highlight set. That part worked correctly.

Two problems remained:

1. **Topic labels themselves were not filtered by hierarchy.** Selecting a
   parent topic highlighted its points but still showed every *other*
   branch's sub-topic labels, and selecting a sub-topic still showed every
   unrelated parent label. There was no notion of "show only this topic's
   sub-topics / parent-topics."

2. **Topic selection had become disabled by default.** The config store's
   initial state had `enableTopicSelection: true`, but `resetToDefaults()`
   set it to `false`. `resetToDefaults()` runs in the visualization
   feature's **unmount cleanup** (`features/visualization.tsx`), and the
   Zustand config store is a module-level singleton, so after the first
   navigation away from a dataset the flag stayed `false` for every
   subsequent mount — i.e. selection was effectively off by default.

## Decision

### 1. Lineage filtering of hierarchy topic labels

Add `computeLineageLabelIds(clusterLabels, selectedObjectIds)` in
`client/src/components/Visualization/utils/topics.ts`. It returns the set of
`ClusterLabel.id`s that lie on the **same hierarchy lineage** as the current
selection — the selected label(s) plus all of their ancestors and
descendants — or `null` when nothing is selected (meaning "no filter").

The lineage is derived **purely from `member_object_ids`** (the same set that
drives point/thumbnail highlighting), so it needs no separate "selected label
id" state and can never drift out of sync with the points subset. It relies
on the top-down HDBSCAN invariant that a child cluster's `member_object_ids`
are a subset of its parent's and that siblings are disjoint. Under that
invariant a label `L` is on the lineage of the selection set `M_sel` exactly
when:

- `M_L ⊆ M_sel` → `L` is the selected label or a **descendant** (sub-topic), or
- `M_sel ⊆ M_L` → `L` is an **ancestor** (parent topic).

Off-lineage labels (sibling / cousin branches) are disjoint from `M_sel` and
fail both tests, so they are dropped. The two subset tests are guarded by a
size comparison so each label runs at most one of them.

In `index.tsx`:

- A memo `lineageLabelIds` calls the helper, gated on
  `enableTopicSelection && selectedTopics.length > 0`. The
  `selectedTopics.length` gate ensures the filter activates **only** for
  topic-label selections — other interactions that also populate
  `selectedObjectIds` (e.g. clicking a sister centroid) leave the labels
  alone.
- Each per-level hierarchy `TextLayer` filters its `data` to
  `levelTopics.filter(t => lineageLabelIds.has(t.topic_id))` when
  `lineageLabelIds` is non-null.

The existing `getColor` dimming is unchanged, so within the surviving lineage
the actively-selected label renders at full opacity and its ancestor /
descendant context renders dimmed.

Scope: this applies to the **HDBSCAN hierarchy path only**. The flat/legacy
topic path has no parent/child relationships, so there is nothing to filter.

**Multi-select nuance:** with several labels selected, `M_sel` is their
union, so the ancestor test keeps only labels that contain *all* of them
(their common ancestors); each selection's own descendants are still kept.
This is exact for the common single-select drill-down and intentionally
declutters cross-branch ancestors when multiple branches are pinned.

### 2. Topic selection enabled by default

Change `resetToDefaults()` in
`client/src/stores/useVisualizationConfigStore.ts` to set
`enableTopicSelection: true`, matching the store's initial state. A comment
documents that the two defaults must stay in sync because `resetToDefaults()`
runs on unmount against the singleton store. `disableAllClustering()` still
sets it to `false` deliberately — with no clustering there are no topics to
select.

## Consequences

- Selecting a topic now declutters the map to that topic's lineage:
  sub-topics when a parent is picked, parent-topics when a sub-topic is
  picked. Points/thumbnails subsetting is unchanged (already correct).
- Topic selection is interactive by default again, on first load and after
  navigating between datasets.
- `lineageLabelIds` is recomputed only when the selection or cluster labels
  change (memoized), not per frame.
- The lineage test assumes the nesting/disjoint invariant of top-down
  HDBSCAN `member_object_ids`. Labels with empty/`null` `member_object_ids`
  cannot be placed on a lineage and are hidden while a selection is active
  (they are also non-interactive, since the click handler needs
  `member_object_ids`).

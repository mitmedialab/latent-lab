# ADR-079: Dataset Details in the Settings panel, and an owner-set default colouring

**Status:** Accepted
**Date:** 2026-10-19
**Builds on:** ADR-059 (owner-controlled per-dataset knobs via
`dataset.settings`), ADR-074 (branded deployments — Mirror's "dot colour
= platform"), ADR-075 (the owner-persisted / viewer-switchable timeline
field, whose precedence rules this reuses)

## Context

Two gaps in the map's Settings panel:

1. **Nothing in the viewer says how a map was made.** The choices that
   shaped a dataset — which engine ran it, which embedding model, whether
   topics came top-down or bottom-up, HDBSCAN or k-means and with what
   knobs, whether images were captioned or embedded, which live-source
   filters applied — are all on the dataset row (`dataset.settings`, the
   pipeline's snapshot of the deployment's effective settings at creation,
   plus the owner's later edits) but surface only piecemeal: an owner sees
   a few of them as editable controls in the panel, a non-owner sees none.
   Comparing two maps, or explaining one, meant asking whoever uploaded it.

2. **Every map opened coloured by `group`,** the dataset's own grouping
   column, which on most uploads is empty or a single value — a map of one
   colour until the viewer finds *Color by → Cluster* in the legend. The
   requested behaviour is the reverse: open on **Cluster** unless the
   dataset's owner has said otherwise, and let the owner say otherwise
   for everyone who opens the dataset (a `region` column, a `year`
   gradient), the way ADR-075 lets them pick the timeline field.

## Decision

### 1. `dataset.settings.default_color_by` (string | null)

One new optional field on `PipelineSettings`
(`shared/ai_client/settings_schema.py`, mirrored byte-for-byte in the
vendored MCP copy `python/src/latentlab/mcp/settings_schema.py`):

- `default_color_by: Optional[str] = None` — `"cluster"`, `"group"` or
  the name of a metadata column. `None` / absent = the built-in default.
- The same `mode="before"` normaliser as `timeline_field`: `None` stays
  `None`; a non-string raises `TypeError`; the string is stripped; `''` /
  whitespace becomes `None` ("back to the built-in"); > 255 characters
  raises `ValueError`.

It lives in the JSON `settings` column, so no migration. Like
`timeline_field`, the name is **not** validated against the metadata
table on write: whether a column exists is decided at read time by the
client against the field list it already fetches, and a column that was
dropped by a reprocess degrades to the built-in default.

### 2. Persistence: owner-only, through the existing settings PATCH

`PATCH /dataset/{id}/settings` (`update_dataset_settings`,
`require_dataset_owner`) runs a `default_color_by` in the body through
`PipelineSettings(default_color_by=...)` and answers 422 with
`detail: "Invalid default_color_by: <msg>"` on `ValidationError`,
`TypeError` or `ValueError`. A normalised `None` is **merged as null**,
never dropped — sending `null` or `''` is how the owner resets.

Non-owners read the owner's choice off the dataset record
(`GET /dataset/slug/{slug}` → `public_mapping_to_dict`), which already
serves `settings` with only the secret-flagged provider keys removed.
`GET /dataset/{id}/settings` stays owner-only. The agent's
`get_dataset_info` safe-key allowlist gains `timeline_field` and
`default_color_by`.

### 3. The built-in default is `cluster` — except on Mirror

`client/src/utils/colorBy.ts` owns `BUILT_IN_COLOR_BY_FIELD`:
`'cluster'` on the platform and filescape builds, `'group'` on
Algorithmic Mirror. Mirror's handoff opens the map on "dot colour =
platform", and the social-media merge writes each row's platform into
`group` (ADR-074), so that brand keeps its documented opening colouring;
`components/brand/mirror/__tests__/mapChrome.test.tsx` still pins it.
`useVisualizationConfigStore`'s initial state and `resetToDefaults`
both read the constant (they must agree — see the store's
`enableTopicSelection` note).

### 4. Precedence in the store: a default never overrides a viewer

`useVisualizationConfigStore` gains `colorBySource: 'default' | 'user'`
and `colorByDatasetId`, mirroring ADR-075's timeline store:

- `setColorByField(field, type)` (the legend's dropdown, the latent
  panel, the chat agent's view actions) marks the choice `'user'`.
- `applyDefaultColorBy(field, type, datasetId)` applies a dataset
  default: always for a **new** dataset id (in-place navigation between
  two datasets must not carry a viewer's choice over), never while the
  source is `'user'` on the same dataset, and as a no-op when the field
  and type are unchanged (so the legend's drag order and a continuous
  range clamp survive a re-render of the record).
- `resetToDefaults` (the page's unmount cleanup) returns to the built-in
  default with `'default'` provenance and no dataset.

The page (`features/visualization.tsx`) resolves the record's
`settings.default_color_by` with `resolveDefaultColorBy(setting,
colorByMetadata, metadataLoading)`: unset → built-in; `cluster` /
`group` → applied at once; a metadata column → applied with its type
from the summary (`is_numeric` → continuous, else discrete) once the
field list carries it, `null` (wait) while the list is still loading,
and the built-in default when the list has settled without it. The
session-only `Cosine: <concept>` fields the latent panel advertises are
never a default.

### 5. The Settings panel

- **Dataset Details** — the first section, an expandable card
  (`components/Settings/DatasetDetails.tsx`, collapsed by default,
  `aria-expanded` button). The pure builder
  `components/Settings/datasetDetailsRows.ts` turns the record and its
  settings into labelled groups: *Source* (type incl. the live-URL
  source kind, engine, URL / ref / folder, item count, sync interval and
  pause), *Models* (embedding provider / model or "Provided by the
  source", dimensions, chat / vision models), *Topics & clusters* (topic
  mode(s), clustering method(s), k-means k, the HDBSCAN knobs only when
  HDBSCAN ran, label sample, concept seeding), *Images*, *Ingest*
  (author chunking, article dating, excluded extensions, native Google
  export, new-file UMAP policy) and *Viewing defaults* (timeline field,
  colouring, layout promotion). A knob the deployment never stamped is
  not listed; the four headline choices (engine, topic mode, clustering,
  embedding model) say "Deployment default" instead so an old dataset
  never reads as empty. The card layers the owner's live copy from
  `GET /settings` over the record's redacted `settings`, so an owner's
  edits elsewhere in the panel show up at once and a non-owner (whose
  `GET /settings` is refused) still gets the record. Styled on the
  panel's token set; the Mirror block re-points it to that brand's mono
  eyebrows, serif name and fog hairlines.
- **Default Colouring** — owner-only (and never in kiosk mode), after
  *Color Palette*: a select of Cluster, Group (Platform on Mirror) and
  every real metadata column. A pick is PATCHed (`null` when it equals
  the built-in default, so "unset" follows the deployment) and applied
  to the owner's own session as a `'user'` choice so they see it. A
  saved column the dataset no longer carries is shown as a disabled
  option so the owner can see what is on the record and change it.

## Consequences

- Every dataset now opens coloured by cluster on the platform build
  (`components/brand/__tests__/platformChrome.test.tsx` pins it; it
  pinned `group` before). Mirror is unchanged.
- The owner's default applies to anonymous readers of a public dataset
  too; any viewer can still switch from the legend, and only the owner's
  switch in the Settings panel sticks. The legend's own dropdown never
  writes — persistence has exactly one control.
- Because the metadata summary arrives after the first paint, a
  column default colours the map by cluster for the first moments and
  then switches; a `cluster` / `group` default applies immediately.
- The chat agent's `reset_view` already colours by cluster; it now
  agrees with the built-in default.
- No server-side consumer of colouring exists, so nothing but the
  settings schema, the PATCH normaliser and the agent allowlist changed
  on the server.

## Alternatives considered

- **Persist the legend dropdown directly for owners.** Rejected: the
  legend is the viewer's control and is used constantly while
  exploring; an owner would keep rewriting the dataset default by
  accident. The default gets its own, explicit control in Settings.
- **Normalise `cluster` to `null` on the server.** Rejected: on Mirror
  the built-in is `group`, so an explicit `cluster` must survive.
  The client stores `null` only when the pick equals that brand's
  built-in.
- **`localStorage` for non-owners.** Rejected for the same reason as
  ADR-075: a public dataset looks the same to every reader the owner
  did not configure.

## Testing

- `tests/test_default_color_by.py` — the `PipelineSettings`
  normaliser (strip, `''` → `None`, non-string, 255 cap, round-trip,
  not secret) and the vendored MCP schema; an AST guard that
  `update_dataset_settings` normalises through `PipelineSettings`,
  answers 422 and merges `None`; `public_mapping_to_dict` keeps both
  viewing defaults and drops the API keys.
- `client/src/utils/__tests__/colorBy.test.ts` — the resolver and the
  owner's option list.
- `client/src/stores/__tests__/useVisualizationConfigStore.colorBy.test.ts`
  — the default / user precedence, new-dataset application, no-op
  re-application, reset.
- `client/src/components/Settings/__tests__/datasetDetailsRows.test.ts` —
  the builder on a bare CSV, a full pipeline snapshot, a k-means-only
  dataset, a live git source, a provided-vector stream, article dating.
- `client/src/components/Settings/__tests__/Settings.datasetDetails.test.tsx`
  — mounted: the card collapses / expands and shows the record for a
  non-owner and the live copy for the owner; the Default Colouring
  control is hidden from non-owners, lists the right options, PATCHes
  and applies a pick, stores `null` for the built-in, and shows a stale
  column disabled.

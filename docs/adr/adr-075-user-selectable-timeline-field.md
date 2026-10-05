# ADR-075: User-selectable timeline field

**Status:** Accepted
**Date:** 2026-09-02
**Builds on:** ADR-059 (owner-controlled per-dataset knobs via
`dataset.settings`), ADR-064 (frontmatter dating — how `Object.date`
gets its value), ADR-065 (chat-agent view actions and the
`get_ui_capabilities` payload)

## Context

The map's timeline slider (the bottom bar) has always been hard-wired
to one column: the server-parsed `Object.date`, served per point as
`Data.date` (an ISO string) by `GET /dataset/slug/{slug}/data`. The
client parses it with `Date.parse`, sizes the slider from the min/max
epoch-ms it finds, and — when no point carries a date at all — falls
back to row order (`timelineMode = 'id'`). There was no other input.

On a projects dataset whose only date column is a full timestamp, the
slider's left label read
**"202"**. One row's date had been parsed into the year 202, so the
slider's minimum sat 1,800 years before the real data and the whole
useful range was squeezed into the right-hand sliver of the track. The
same dataset carried a perfectly good `year` metadata column that the
slider could not use.

Patching that one row would fix that one dataset. The general shape
of the problem is that a dataset's *best* time axis is often not the
one the ingest pipeline happened to parse: a CSV has a `published` or
`fiscal_year` column, a git-sourced dataset has `commit_date`
(ADR-058), a survey has a numeric `wave` — and sometimes the right
axis is not a date at all (a version number, a score) but "sweep
through it in order" is still the question. ADR-064 already
established that dates are written at ingest and `Reprocess` does not
rewrite them, so re-dating `Object.date` is a re-ingest, which is far
too heavy a lever for "use that column instead".

So the fix is a per-dataset, viewer-switchable mapping from a metadata
field to the slider, in the same owner-controlled `dataset.settings`
shape as ADR-059 / ADR-064: the owner's choice is what the dataset
opens with for everyone, and any viewer can still switch for
themselves without touching the dataset.

## Decision

### 1. `dataset.settings.timeline_field` (string | null)

One new optional field on `PipelineSettings`
(`shared/ai_client/settings_schema.py`, mirrored byte-for-byte in the
vendored MCP copy `python/src/latentlab/mcp/settings_schema.py`):

- `timeline_field: Optional[str] = None` — the name of the metadata
  column the slider is mapped to. `None` / absent = the built-in
  parsed date (`Object.date`).
- A `mode="before"` validator normalizes on write: `None` stays
  `None`; a non-string raises `TypeError`; the string is stripped;
  `''` / whitespace-only becomes `None` ("reset to the built-in
  date"); anything longer than 255 characters raises `ValueError`.

It lives in the JSON `settings` column, so no migration.

The name is deliberately **not** validated against the dataset's
metadata table on write. Whether a column is usable is decided at read
time by the classification heuristic (§4), identically on both sides;
a persisted field that later disappears or stops being eligible
(e.g. after a reprocess drops the column) silently falls back to the
built-in date, and the picker says so.

### 2. Persistence: owner-only, through the existing settings PATCH

Writes go through the existing `PATCH /dataset/{id}/settings`
(`update_dataset_settings` in `app_server/main.py`, guarded by
`require_dataset_owner`, merging the JSON body into
`dataset.settings`). When `timeline_field` is in the body it is run
through `PipelineSettings(timeline_field=...)` so what is persisted is
exactly what the schema would accept; `ValidationError`, `TypeError`
and `ValueError` all become HTTP 422 with `detail: "Invalid
timeline_field: <msg>"`. A normalized `None` is merged as `null`, not
dropped — sending `null` (or `''`) is how the owner resets to the
built-in date. The response shape (`{"settings": <merged dict>}`) is
unchanged.

Reads need no new endpoint: `GET /dataset/slug/{slug}` already returns
`settings` (secrets redacted by `app_server/utils/dict_utils.py`) to
anyone who can read the dataset, including anonymous viewers of public
datasets. The client reads `dataset.settings.timeline_field` off the
SSR dataset record (`client/src/app/[dataset]/page.tsx` →
`features/visualization.tsx`), which is how a non-owner — signed in or
not — opens the dataset on the owner's choice.

### 3. Session-only override for non-owners, with default-vs-user precedence

`useTimelineStore` (`client/src/stores/useTimelineStore.ts`) gains
`timelineField: string | null` and `timelineFieldSource: 'default' |
'user'`, and one mutator `setTimelineField(name, source, datasetId?)`:

- `features/visualization.tsx` applies the dataset's persisted value
  with `source = 'default'` and the dataset id (effect keyed on
  `[dataset.id, dataset.settings?.timeline_field]`). The store
  remembers that id (`timelineFieldDatasetId`): the first default seen
  for a *different* dataset always applies, so a viewer's choice on the
  previous dataset never leaks into the next one even when in-place
  navigation between two dataset routes does not unmount the map.
- The picker applies the viewer's choice with `source = 'user'`.
- A `'default'` call is **ignored** while the current source is
  `'user'`; a `'user'` call always applies. A call with an unchanged
  name is a no-op (except that a same-name `'user'` call promotes the
  source). An actual field change first calls `stopAutoplay()`, since
  a running interval captured the previous field's range and step.
- `resetTimeline()` (called on unmount) clears all of it, so the next
  dataset opens on its own default.

Ownership on the client is resolved by `useIsDatasetOwner(dataset)`
(`client/src/hooks/useIsDatasetOwner.ts`): `useSession().status ===
'authenticated'` and `String(session.user.id) ===
String(dataset.owner_id)` — the same comparison the homescreen tiles
use. The picker (`client/src/components/TimelineFieldModal`) always
calls `setTimelineField(name, 'user')` first so the map reacts
immediately, and only when `isOwner` follows up with
`api.patch('/dataset/{id}/settings', { timeline_field: name | null })`
(with a "Saving…" state; a failed PATCH shows an inline error and keeps
the local selection). Signed-in non-owners and anonymous viewers never
PATCH — their choice lives in the store for the life of the page and
is never written anywhere (no `localStorage` either; see
*Alternatives*). The footer says which of the two is happening:
"Saved to this dataset — everyone who opens it will see this field on
the timeline." vs. "Applies to this session only. The dataset owner
can save it for everyone."

The SSR `dataset` record does not refresh after an owner's PATCH; that
is fine because the store's `'user'` selection already equals the value
that was just saved.

### 4. The classification heuristic (shared, pinned by a fixture)

A metadata field, as served by `GET /dataset/slug/{slug}/metadata`
(`{ name, is_numeric, values: [{object_id, value}] }`), is classified
into one of three kinds — or rejected — by the **same** rules in
TypeScript (`classifyTimelineValues` in `client/src/utils/timeline.ts`)
and Python (`classify_field_values` in `app_server/timeline_field.py`):

- **Numeric field → `year`** when every finite value is an integer in
  the half-open range `[1000, 3000)`. Mode `date`; slider value =
  epoch ms of Jan 1 00:00 UTC of that year (`Date.UTC(y, 0, 1)` /
  `calendar.timegm`). `[202, 2026]` — the shape of the original bug —
  is *not* a year column and falls through to the next rule.
- **Numeric field → `number`** otherwise. Mode `numeric`; slider value
  = the number itself.
- **Categorical (string) field → `date`** when at least 80% of the
  non-empty values parse as a date (`Date.parse` on the client with
  naive ISO date-times pinned to UTC; `dateutil.parser.parse` on the
  server with naive results treated as UTC; sub-millisecond precision
  truncated on both). Mode `date`; slider value = epoch ms. Values
  that fail to parse are simply omitted from the map — those points
  fall back to the timeline's max, exactly like undated points do
  today. Below 80% the field is not eligible ("values are not
  dates"). Empty / whitespace values are excluded from the
  denominator, and the ratio is computed as `parsed / total >= 0.8`
  (a division, so an exact 80% share compares equal on both sides).
- A field is **eligible** only if it yields at least 2 mapped values
  and `max > min` (otherwise "only one value"; an all-empty field is
  "no values").

The server additionally has `classify_raw_column`, which splits raw
`metadata-table-{id}` values exactly like `get_metadata_fields_for_dataset`
does (any finite `float()`-able value makes the column numeric and only
numerics are kept; otherwise trimmed strings, skipping
`''`/`nan`/`none`/`null`), and `resolve_timeline_capabilities(session,
dataset_id, field_name)`, which reflects the metadata table, classifies
the column and never raises (missing table/column, reserved columns
`object_id`/`dataset_id`/`sisters`, or any exception → `None`).

Both implementations are pinned by one shared fixture,
`tests/fixtures/timeline_field_cases.json` (29 cases: ISO dates with
and without offsets, integer years incl. the `[1000, 2999]` boundaries,
`[202, 2026]`, floats, negatives, large ids, plain text, exactly-80% /
60% / just-below-80% date shares, empties excluded from the
denominator, single-value and duplicate-only ineligibility, empty
fields). The client consumes a byte-identical vendored copy at
`client/src/utils/__tests__/fixtures/timeline_field_cases.json`;
`tests/test_timeline_field.py::test_vendored_client_fixture_is_byte_identical`
fails if the two drift.

### 5. A third timeline mode: `numeric`

`TimelineMode` widens from `'date' | 'id'` to `'date' | 'id' |
'numeric'` through `createFormattedData` (new trailing
`timelineValueMap` parameter), `Visualization` (new `timelineValueMap`
prop), `RangeSlider`, `BottomNav`, `applyUiActions` and
`useAddDatasets`.

On the client, a resolved field becomes an `object_id → slider value`
map (`resolveTimelineFieldByName(metadata, timelineField)` →
`setTimelineFieldData`, recomputed whenever the react-query metadata
refetches but never touching the selection itself).
`createFormattedData` writes that mapped value into
`FormattedData.date` (unmapped → `maxDate`), so the deck.gl timeline
filter, contour/bucket helpers and everything else that compares
`FormattedData.date` against `timelineRange` keep working unchanged —
they just run in the field's units. `initializeTimeline` sizes the
slider from the mapped values of the *loaded* points
(`getMappedRange`: ≥ 2 mapped, `max > min`) and only falls through to
the legacy date → id path when too few map (e.g. an overlay dataset
without that column); `useAddDatasets` now delegates to it so a custom
field survives overlay loads.

Because a resolved field's values are pinned to UTC (year → Jan 1
00:00 UTC, strings through `parseTimelineDate`), `BottomNav` passes
`utc={timelineFieldData != null}` to `RangeSlider`, which then formats
the thumb labels from the UTC getters and shifts the `DatePicker` both
ways (`toLocalView` / `fromLocalView`), so a viewer west of Greenwich
reads "1999 – 2015" rather than "1998 – 2014" and a picked year lands
exactly on Jan 1 00:00 UTC (the value the items carry, so the window
still contains them). The built-in `Object.date` path keeps its
local-time semantics: the server serves naive ISO strings that
`Date.parse` reads as local, and labels/values agree that way. The
`maxDate` fallback for unmapped points and the deck.gl `filterRange`
bounds use `??` rather than `||`, since `0` is a real bound for a
numeric field.

`/metadata` is fetched client-side after first paint, so the picker
receives `metadataLoading` (react-query `isPending`) and, while it is
set, shows a "Loading fields…" row with `aria-busy` on the radiogroup
instead of asserting "no eligible field" / "field unavailable", and
disables *Reset to Date* so a persisted field cannot be wiped on false
information.

In `numeric` mode: slider labels are plain numbers
(`Intl.NumberFormat('en-US', { maximumFractionDigits: 2 })`), there is
no date picker on the handles and no Year/Month/… unit dropdown (the
unit slot shows the field name instead, and an open dropdown is
closed if the mode changes under it), the slider `step` is `1` when
every mapped value is an integer else `(max − min) / 1000`, and
autoplay advances `1` per tick when all integers else `(max − min) /
100` (`timelineStep` / `timelineAutoplayStep` in the store). `year`
and `date` kinds run the existing date-mode UI (unit dropdown, date
pickers, `calculateAutoplayScale`).

### 6. The picker UI

A 28 px calendar button (`FaCalendarAlt`, `aria-label="Choose timeline
field"`, `title="Timeline: <field|Date>"`) is the first child of the
timeline bar's `.wrapper` — the top-left corner of the bottom bar — and
renders even when the slider has no range. It gets a primary-colored
ring and dot while a custom field is active. It opens
`TimelineFieldModal`: a portaled `role="dialog"` (Escape / backdrop /
× close, focus moved in and restored to the opener) listing
`buildTimelineFieldOptions(metadata, dataPoints)` as `role="radio"`
rows — the built-in *Date (built-in)* first, then every metadata field
with values sorted by name — each with a kind badge, a formatted
min–max preview and "n of N items" coverage; ineligible rows are
disabled with their reason. A persisted field that is missing or no
longer eligible shows an "… — using Date" note; "Reset to Date"
appears while a custom field is active; rows are disabled while a
PATCH is in flight.

### 7. Agent capabilities

The chat agent's `get_ui_capabilities` payload
(`_build_capabilities` in `app_server/agentic_qa.py`) now reads the
dataset's persisted `timeline_field` (`_dataset_timeline_field`, a
lazy try/except import of the `Dataset` model), resolves it with
`resolve_timeline_capabilities`, and reports:

- `timeline_mode`: `'date' | 'id' | 'numeric'` — now explicitly the
  **units** of `date_range` (epoch ms / row ids / raw field values);
- `timeline_field` (`null` = built-in) and `timeline_field_kind`
  (`'date' | 'year' | 'number'`);
- `has_dates` = `timeline_mode == 'date'`; `autoplay_supported` is
  true for dates *or* a numeric field; numeric `date_range` is
  `floor(min)` / `ceil(max)` as integers.

A resolved field wins over the legacy `Object.date` / id ranges;
an unset or unresolvable field leaves the payload exactly as before.
`set_timeline_range` and `play_timeline` accept `number` bounds in the
timeline's units (`_timeline_bound`; floats only in numeric mode) and
`play_timeline` is gated on `autoplay_supported` instead of
`has_dates`. The tool descriptions, two system-prompt lines and
`docs/spec-agentic-ui-actions.md` say so.

## Consequences

**What changes for viewers**

- A dataset opens on the owner's field for everyone, including
  anonymous readers of a public dataset. Any viewer can switch fields
  from the timeline bar; only the owner's switches stick.
- Points whose value for the chosen field is missing or unparseable
  sit at the timeline's max (the existing "undated" behaviour), so a
  window that includes the right edge always shows them.
- The fix for that projects dataset is now "owner picks `year`", not a data
  edit; the bad `Object.date` row is still there and still shows up
  under *Date (built-in)*.
- An overlay (combined-dataset) load re-sizes the slider from the
  mapped values of whatever is loaded; if fewer than two points map,
  the slider falls back to the legacy date → id path for that load.

**What does not change**

- `Object.date`, ingest (incl. ADR-064 frontmatter dating), and every
  server-side consumer of `Object.date`: the `date` served by
  `GET /dataset/slug/{slug}/data`, `/object/{id}` and the embeddings
  endpoint, `GET /timeseries/{id}` (pandas over `obj.date`), and the
  agent's `rank_documents_by_field('date')` (which still ranks by
  `Object.date` and only emits a window when `has_dates`).
- The Metadata Filters panel's built-in *Date* filter still reads
  `item.date` (`Object.date`), independent of the slider's field.
- The semantic-axes time axis (`xAxis === 'time'`) labels points with
  `new Date(FormattedData.date).getFullYear()` and buckets the
  trendline by `new Date(point.date)`; since `FormattedData.date`
  now carries the slider value, those views are only meaningful in
  `date` mode (built-in, `date` or `year` kinds) — in `numeric` mode
  they would read raw numbers as epoch ms. The sisters *Aligned* view
  and the contour/bucket helpers compare `FormattedData.date` against
  the timeline window in the same units, so they follow whichever
  field is active.
- Ephemeral non-owner choices are invisible to the chat agent: its
  server-side capabilities only see the persisted
  `settings.timeline_field`, so `date_range` / `timeline_mode` may
  disagree with a non-owner's session slider. The client already
  mitigates the common case — `applyAgentActions` derives the window
  for cited points from the points' own client-side values
  (`getTimelineWindowForIds` now takes the value map) and clamps
  absolute bounds into `minMaxYears` — but an absolute
  `set_timeline_range` from the agent is in the *persisted* field's
  units.
- The picker resolves eligibility from the metadata payload the client
  already fetches; no extra request. On the server the reflection in
  `resolve_timeline_capabilities` runs only when the agent builds
  capabilities for a dataset with a persisted field.

## Alternatives considered

- **Fix the dataset's data.** Correct the one row (or re-upload) and
  keep the timeline hard-wired to `Object.date`. Rejected: it fixes
  one dataset, not the class of problem, and ADR-064 shows re-dating
  existing objects means a fresh ingest anyway.
- **A re-ingest date-column remap** (an ingest-time `date_column`
  setting that re-parses `Object.date` from a chosen CSV column).
  Rejected for this request: it would only apply on re-ingest (not on
  `Reprocess`), it cannot express a numeric axis, and it would be a
  single global choice per dataset rather than something a viewer can
  flip. It remains a reasonable follow-up for owners who want the
  *built-in* date corrected everywhere `Object.date` is used
  (search, `/timeseries`, the Metadata Filters date filter).
- **`localStorage` persistence for non-owners.** Rejected per the
  request: a non-owner's choice is session-only — it is applied to the
  store immediately and never written anywhere, so a public dataset
  looks the same to every reader the owner did not personally
  configure.
- **Validating `timeline_field` against the metadata table on
  PATCH.** Rejected: the column set changes on reprocess, the same
  heuristic decides eligibility at read time on both sides, and a
  stale name degrades gracefully to the built-in date with an
  explanatory note in the picker.

## Testing

- `tests/test_timeline_field.py` — every shared fixture case against
  `classify_field_values`; `year_to_epoch_ms` / `parse_date_value`
  units and truncation; `classify_raw_column` splitting;
  `resolve_timeline_capabilities` end-to-end on in-memory SQLite and
  its never-raises contract; the `PipelineSettings.timeline_field`
  normalizer (strip, `''` → `None`, non-string, 255 cap, round-trip)
  and the vendored MCP schema; an AST guard that
  `update_dataset_settings` normalizes through `PipelineSettings`,
  returns 422, and merges `None`; `_timeline_capabilities` and the real
  `_build_capabilities` on a scripted fake session; the
  `set_timeline_range` / `play_timeline` handlers in numeric and id
  modes; the byte-identity of the vendored client fixture.
- `tests/fixtures/timeline_field_cases.json` — the canonical shared
  fixture; `client/src/utils/__tests__/fixtures/timeline_field_cases.json`
  is its byte-identical copy.
- `tests/test_mcp_settings_schema_parity.py` — the existing
  byte-identity check between `shared/ai_client/settings_schema.py`
  and the vendored MCP copy, which now includes the `timeline_field`
  block; `tests/test_pipeline_settings_schema.py` is unchanged and
  still green.
- `client/src/utils/__tests__/timeline.test.ts` — the 29 fixture cases
  against `classifyTimelineValues`, step / autoplay-step derivation,
  year → Jan 1 UTC, the 80% denominator, `parseTimelineDate` UTC
  pinning, `resolveTimelineField[ByName]`, `buildTimelineFieldOptions`,
  `formatTimelineValue`, `getTimelineValue` / `getMappedRange` /
  `getTimelineWindowForIds` with a value map.
- `client/src/stores/__tests__/useTimelineStore.test.ts` —
  default-vs-user precedence, no-op / source promotion, `''` → `null`,
  autoplay stopped on change, `setTimelineFieldData`,
  `initializeTimeline` (numeric field over loaded points, year field
  as a date axis, fall-through to date and to id), `resetTimeline`.
- `client/src/components/BottomNav/__tests__/BottomNav.test.tsx` — the
  picker button and modal contents; owner persists via PATCH;
  signed-in non-owner and anonymous viewer never PATCH; Reset to Date;
  inline error keeps the local selection; numeric-mode bar (field name
  in the unit slot, no dropdown, field step on the slider); date-mode
  bar unchanged; missing-field note; Escape / close / backdrop; the
  button renders without a slider range; loading state (no false
  "unavailable" / "no eligible field", `aria-busy`, Reset disabled).
- `client/src/components/BottomNav/__tests__/BottomNav.timezone.test.tsx`
  — pins `TZ=America/New_York` and checks that a `year` field labels
  the bar "1999" / "2015" (not the previous local year), that every
  date scale formats from the UTC fields with `utc`, that a year picked
  in the date picker comes back as Jan 1 00:00 UTC, and that the
  built-in path still labels in local time.
- `tests/test_agentic_ui_actions.py` — unchanged, still green with the
  widened capabilities payload.

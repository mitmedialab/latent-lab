# Cross-Dataset Concepts & Topics — Scoping (D19 rider)

*Scoping document for the track the owner prioritized on 2026-08-13
("scope out concepts and topics that span across datasets — the ability to
look across datasets"). Companion to the backend redesign spec (§8) and
ADR-072. This is a scoping document: it fixes the shape, phases, and
decision points; implementation follows owner sign-off on the questions
in §8.*

---

## 1. What exists today, and why it doesn't generalize

Two features already reach across datasets, and both are built on the same
unsound assumption:

- **The grid view's borrowed tree** (`POST /dataset/{id}/grid-topic-assignment`):
  takes a `target_dataset_id`'s topic tree and argmax-assigns *other*
  datasets' objects to its leaves by raw cosine between each object's
  embedding and the tree's topic embeddings. There is **no
  embedding-space check anywhere on this path** — it works only because
  deployments have historically run one global embedding model. Under the
  v2 engine, spaces are frozen per dataset by design (D5); two datasets
  may legitimately have different providers, models, and dimensionalities,
  and this cosine is then either a crash (dims mismatch) or — worse —
  silently meaningless numbers.
- **Concept projections** (semantic axes): per-dataset
  `ConceptProjection` rows carry a `direction_vector` **in that dataset's
  embedding space** (the row even records `embedding_model`). The concept
  itself — "how mature is this project", "climate relevance" — is clearly
  cross-dataset as an *idea*, but its vector artifact is not portable.

Also relevant: v2 `addl` overlays are currently skipped loudly (ADR-070
hardening) precisely because cross-dataset projection into one layout was
unsound to do implicitly. This track is where overlays come back —
soundly.

## 2. The foundational invariant

> **Text transfers across datasets; vectors do not.**

- A topic's identity is its `canonical_text` + `aliases` (v2 schema). Text
  compares across any two datasets, always, regardless of embedding
  models. The harmonization machinery (H1 alias match, H3 LLM veto) is
  already text-native.
- A concept's identity is its name/description/exemplar-spec — also text.
- Embedding comparisons are valid only within one **space signature**
  (provider, model, dims, normalization — already frozen per dataset).

Every cross-dataset operation therefore runs at one of three
**comparability tiers**, checked explicitly, never assumed:

| Tier | Condition | What's allowed |
|---|---|---|
| **T1 — shared signature** | both datasets' primary spaces have identical signatures | direct vector ops: cosine blocking, argmax assignment, transform into each other's projections |
| **T2 — aligned spaces** | a `space_alignment` row (D6 hook, already in schema) maps space A→B | vector ops through the alignment map, quality-bounded by the stored alignment score |
| **T3 — text only** | always | alias/lexical matching + LLM canonicalization; membership via linked topics; no geometry |

T3 is the universal floor: **the cross-dataset lens works between any two
datasets on day one**, and T1/T2 add geometry where it is honest to do so.
(In practice most single-deployment datasets share one signature, so T1
covers the common case immediately.)

## 3. Product surface (what "look across datasets" means)

Ranked by expected value, all ACL-filtered to datasets the caller can
read:

1. **Concept search / dataset discovery** — "which of my datasets talk
   about *carbon capture*?" One query over the linked vocabulary returns
   datasets + per-dataset member counts + top topics, each row deep-
   linking into that dataset's map with the topic highlighted.
2. **Cross-dataset topic view** — pick a concept, see its members from
   several datasets side by side (list/compare view first; map overlay at
   T1/T2 only).
3. **Portable concept axes** — define a concept once (description or
   exemplars), instantiate it as a `ConceptProjection` in any dataset:
   the direction is **re-derived in each dataset's own space** from the
   shared spec (the existing exemplar/description machinery, called per
   dataset) — never copied vectors.
4. **Sound borrowed-tree grid** — the existing grid feature, rebuilt on
   tiers: T1 datasets argmax-assign as today (labeled `assign`, D15);
   others fall back to T3 link-based membership. Never silent cross-space
   cosine. (Grid stays secondary per D19 — this is parity + soundness,
   not expansion.)
5. **Map overlays (addl) for v2** — T1: transform the addl dataset's item
   embeddings through the primary's persisted projection model. T2:
   through the alignment first. Otherwise: refused with the reason on the
   wire.

## 4. Data model (proposal)

Two small tables on the v2 schema; per-dataset topic sets stay exactly as
they are (dataset-scoped remains v1 truth — D19). Cross-dataset identity
is a **link layer above** them, not a merge of them:

```sql
concept (                        -- the cross-dataset identity object
  id, owner_id TEXT,             -- creator (user-scoped, like datasets)
  visibility TEXT,               -- 'private' | 'public'
  canonical_text TEXT, aliases TEXT[],
  description TEXT,
  axis_spec JSONB NULL,          -- optional: exemplar/description spec for
                                 -- instantiating per-dataset concept axes
  created_at, updated_at
)

concept_link (                   -- concept ↔ one dataset's topic
  concept_id FK, dataset_id BIGINT, topic_node_id FK,
  match TEXT,                    -- 'alias' | 'embedding' | 'llm' | 'user'
  score REAL,                    -- similarity at link time (NULL for alias/user)
  created_at,
  PRIMARY KEY (concept_id, topic_node_id)
)
```

Why a link layer and not a global topic table: per-dataset harmonization
stays the source of truth (its fixpoint/alias machinery is already built
and tested); links are derived, rebuildable, and **retire with the topic
set generation they point at** (a dataset's topic rebuild re-links — same
producer-scoped discipline as everything else). Deleting a dataset
cascades its links; a concept with zero links is just a saved search.

**Registry population** is by promotion, not by default: concepts are
created (a) explicitly by a user ("track this across my datasets"), or
(b) by an opt-in per-dataset flag (`settings.share_topics = true`) that
lifts that dataset's top-N topics into the owner's registry. The
alternative — auto-lifting every topic of every dataset — creates an
unbounded, noisy global vocabulary and a privacy surface; rejected
(§8 Q2 confirms).

## 5. Linking pipeline

A `concept_link_sync` job per (concept ∪ dataset) change, reusing the
harmonization stages against the registry instead of a topic set:

1. **L1 (=H1)** — alias/lexical match: concept canonical+aliases vs the
   dataset's leaf `topic_node` canonical+aliases (normalized at match
   time). Free, works at T3.
2. **L2 (=H2)** — embedding blocking, **only between same-signature
   spaces** (T1) or through an alignment (T2): concept text embedded in
   the dataset's space (text is portable — embed it wherever needed),
   cosine ≥ τ_block against topic embeddings. Cross-signature pairs skip
   to L3 or stop.
3. **L3 (=H3)** — LLM veto with the D18 calibration: link only
   same-concept near-synonyms; "deep learning" never links to a
   "machine learning" concept.
4. Links written with `match` provenance; re-running is a fixpoint no-op
   (same convergence memory pattern: accepted aliases append to the
   concept).

Triggers: topic set rebuilt/updated → re-link that dataset; concept
created/edited → link across the owner's readable datasets. Both are
ordinary queue jobs with content keys.

## 6. Serving (new, all under /v2)

```
GET  /v2/concepts?q=…                       search caller's visible registry
POST /v2/concepts                           create (name, aliases, description, axis_spec?)
GET  /v2/concepts/{id}/datasets             readable datasets carrying it: counts, top topics, deep links
GET  /v2/concepts/{id}/items?datasets=…     federated members (per-dataset ACL re-checked)
POST /v2/concepts/{id}/instantiate-axis     create the per-dataset ConceptProjection from axis_spec
POST /v2/concepts/{id}/links                user link/unlink (match='user', protected from auto-unlink)
```

ACL rule everywhere: a cross-dataset response never includes a dataset
the caller couldn't read directly; counts are computed after the filter,
not before (no count-based information leaks about private datasets).
**Tenant isolation is absolute**: tenant-provisioned datasets never join
a cross-tenant registry regardless of flags.

## 7. Phases & sizing

| Phase | Scope | Size |
|---|---|---|
| **X0 — federated topic search** | `GET /v2/topics/search?q=` over the caller's readable datasets' `topic_node` text (+aliases) — and, as a federation floor, legacy datasets' `topic` text too (tagged by engine; most real datasets are legacy until P4 migration completes). No schema, no jobs — a query + endpoint + tests. Immediate "look across datasets" value. **[SHIPPED with D29–D33]** | small (days) |
| **X1 — registry + links** | `concept`/`concept_link` migration, linking pipeline (L1–L3), CRUD + datasets/items endpoints, opt-in topic lifting, fixpoint + ACL tests. The heart of the track. | medium (~1 phase-sized PR) |
| **X2 — portable axes** | `axis_spec` instantiation → per-dataset `ConceptProjection` via the existing concept machinery; axis values comparable across datasets *as rankings* (per-space calibration documented — raw projections are not cross-space comparable and are never presented as such). | small–medium |
| **X3 — sound grid + T1 overlays** | Borrowed-tree grid rebuilt on tiers; v2 `addl` overlay for same-signature datasets (transform through the primary's persisted model, points tagged with source dataset). | medium |
| **X4 — T2 alignment** | The D6 track: anchored Procrustes/linear maps in `space_alignment` (shared/near-duplicate items as anchors, else labeled anchor sets), upgrading L2 and overlays to cross-signature pairs with quality bounds. | the research-y one; last |

X0 and X1 are independent of X4 entirely — the text floor means **no part
of the near-term track waits on alignment research**.

## 8. Decision questions (proposals in bold)

**ALL RESOLVED 2026-08-14 — owner accepted every proposal (D29–D33):**
D29 per-user registries + public visibility; D30 opt-in lifting only
(`share_topics`), never auto-lift; D31 own-datasets default with
`include_public=true` toggle; D32 X0 ships immediately on the current
branch; D33 axis values are rankings-only until X4.

1. **Registry scope.** Per-user registries (concepts owned like datasets,
   shareable via `visibility='public'`), or one deployment-global
   registry? **Proposed: per-user + public visibility, mirroring the
   dataset ACL model — the schema has no org/workspace construct and this
   track shouldn't invent one.**
2. **Auto-lift vs opt-in.** Should every dataset's topics automatically
   feed its owner's registry? **Proposed: no — explicit concept creation
   plus a per-dataset `share_topics` opt-in. Auto-lift creates unbounded
   vocabulary noise and makes private-dataset topics discoverable by
   accident.**
3. **Public reach of discovery.** Does concept/dataset discovery span
   *public datasets I don't own* (a deployment-wide research lens), or
   only my own + explicitly shared? **Proposed: own datasets by default
   with an `include_public=true` toggle — public datasets are already
   readable, so this leaks nothing new, but the default keeps "my
   datasets" the primary mental model.**
4. **X0 timing.** Ship X0 (federated topic text search) immediately on
   the current branch, ahead of the registry design landing? **Proposed:
   yes — it is small, self-contained, and its endpoint shape survives X1
   unchanged.**
5. **Axis-value comparability posture.** X2 axes across datasets: present
   per-dataset *rankings* only (safe), or attempt calibrated absolute
   scores (needs anchor calibration, drifts into X4 territory)?
   **Proposed: rankings only until X4.**

## 9. Explicitly out of scope

- Unsupervised embedding translation (reaffirming D6 — out of scope,
  period).
- Cross-**tenant** anything.
- Merging datasets or moving items between them (a concept view is a
  lens, never a container).
- Cross-deployment federation.

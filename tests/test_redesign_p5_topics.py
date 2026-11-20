"""Phase 5: the analysis plane — bottom-up harmonized topics, top-down
clustering, the persisted depth tree, generational refits with Procrustes
alignment, drift triggers, promotion + retention.

Same harness as the other redesign suites: live pgvector Postgres, real
queue + real handlers. The LLM seams (extraction, canonicalization,
labeling) and the embedding seam are monkeypatched with DETERMINISTIC
fakes whose geometry encodes the decisions under test (e.g. "ai" ≈
"artificial intelligence" above τ_block; "machine learning" ≈ "deep
learning" above τ_block too — so only the LLM veto keeps them apart, D18).

Pinned decisions: D15 (LLM membership canonical; 'assign' labeled), D17
(1–5 soft), D18 (near-synonym-only merges), D20 (punctuation preserved),
D21 (canonical re-embedded), D22 (raw-count rank), D23 (re-harmonization
bundles with refits), D25 (retention 2 gens/90 days configurable), D26
(auto-promote off by default), §7.3 (harmonization is a fixpoint), §7.5
(tree is complete — nothing discarded).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(
            sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)")
        )
    V2Base.metadata.drop_all(eng)
    V2Base.metadata.create_all(eng)
    yield eng
    V2Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def S(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


# Controlled topic-string geometry: near-synonyms sit ≥ 0.99 cosine;
# related-but-distinct concepts ALSO sit ≥ 0.99 (so blocking pairs them
# and only the LLM veto separates them); unrelated topics are orthogonal.
_TOPIC_VECTORS = {
    "ai": [1.0, 0.0, 0.0, 0.0],
    "artificial intelligence": [0.99, 0.1, 0.0, 0.0],
    "machine learning": [0.0, 1.0, 0.0, 0.0],
    "deep learning": [0.1, 0.99, 0.0, 0.0],
    "climate change": [0.0, 0.0, 1.0, 0.0],
    "covid-19": [0.0, 0.0, 0.0, 1.0],
}


@pytest.fixture()
def fake_embedder(monkeypatch):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        out = []
        for t in texts:
            known = _TOPIC_VECTORS.get(t.strip().lower())
            if known is not None:
                out.append(list(known))
            else:
                out.append([
                    float(len(t)) / 10.0,
                    float(len(t.split())),
                    float(sum(map(ord, t[:5])) % 97) / 97.0,
                    1.0,
                ])
        return out

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


@pytest.fixture()
def extract_seam(monkeypatch):
    """Per-item raw topics keyed by item title; records call count."""
    state = {"by_title": {}, "calls": []}

    import shared.analysis.topics_bottom_up as bu

    def _fake_extract(title, content):
        state["calls"].append(title)
        return list(state["by_title"].get(title, []))

    monkeypatch.setattr(bu, "_llm_extract_topics", _fake_extract)
    return state


@pytest.fixture()
def canon_seam(monkeypatch):
    """Deterministic canonicalization implementing D18: 'ai' merges into
    'artificial intelligence'; 'deep learning' is REJECTED from any group
    (a different concept). Records the groups it saw."""
    state = {"groups": []}

    import shared.analysis.topics_bottom_up as bu

    def _fake_canon(members):
        state["groups"].append([m["text"] for m in members])
        texts = {m["text"] for m in members}
        if {"ai", "artificial intelligence"} & texts:
            merge = sorted(texts & {"ai", "artificial intelligence"})
            return {
                "canonical_name": "artificial intelligence",
                "merge": merge,
                "reject": sorted(texts - set(merge)),
            }
        if "machine learning" in texts:
            return {
                "canonical_name": "machine learning",
                "merge": ["machine learning"],
                "reject": sorted(texts - {"machine learning"}),
            }
        first = sorted(texts)[0]
        return {
            "canonical_name": first,
            "merge": [first],
            "reject": sorted(texts - {first}),
        }

    monkeypatch.setattr(bu, "_llm_canonicalize_group", _fake_canon)
    return state


@pytest.fixture()
def world(engine, S):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    with engine.begin() as conn:
        ds = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds, adapter_type="upload")
        space = EmbeddingSpace(dataset_id=ds, provider="test", model="f4", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {"dataset_id": ds, "source_id": src.id, "space_id": space.id}
        s.commit()
    return ids


DOCS = [
    ("d1", "alpha doc about neural networks and their many uses today"),
    ("d2", "beta doc on statistical learning methods for tabular data"),
    ("d3", "gamma doc regarding rising sea levels and warming climate"),
    ("d4", "delta doc about pandemic era public health measures"),
]


def _ingest(S, world, rows):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=t, title=n) for n, t in rows]
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=False
    )


def _fit(S, world):
    from shared.analysis import enqueue_projection_for_batch
    from shared.ingest import drain_queue_sync

    class _R:
        retracted = []

        def touched(self):
            return []

    with S() as s:
        enqueue_projection_for_batch(s, world["dataset_id"], world["space_id"], _R())
    drain_queue_sync(S)


def _topics_update(S, world, item_ids, retracted=None):
    from shared.analysis.topics_bottom_up import topics_update

    with S() as s:
        return topics_update(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "item_ids": item_ids,
                "retracted_ids": retracted or [],
            },
        )


def _item_ids(S, world):
    from shared.database.v2.models import Item

    with S() as s:
        return {
            i.native_id: i.id
            for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"])
        }


def test_harmonization_merges_synonyms_vetoes_siblings_preserves_punctuation(
    S, world, fake_embedder, extract_seam, canon_seam
):
    from shared.database.v2.models import TopicMember, TopicNode, TopicSet

    extract_seam["by_title"] = {
        "d1": ["ai", "deep learning"],
        "d2": ["ai", "machine learning"],
        "d3": ["climate change", "machine learning"],
        "d4": ["covid-19", "artificial intelligence"],
    }
    _ingest(S, world, DOCS)
    _fit(S, world)
    ids = _item_ids(S, world)

    result = _topics_update(S, world, list(ids.values()))
    assert result["new_canonicals"] >= 4

    with S() as s:
        ts = (
            s.query(TopicSet)
            .filter(
                TopicSet.dataset_id == world["dataset_id"],
                TopicSet.producer == "bottom_up",
                TopicSet.state == "ready",
            )
            .one()
        )
        nodes = {
            n.canonical_text: n
            for n in s.query(TopicNode).filter(
                TopicNode.topic_set_id == ts.id, TopicNode.level == 0
            )
        }
        # D18: the synonym pair merged under one canonical, with the raw
        # string preserved as an alias…
        assert "artificial intelligence" in nodes
        assert "ai" in (nodes["artificial intelligence"].aliases or [])
        assert "ai" not in nodes
        # …while the sibling pair stayed apart despite ≥τ_block cosine.
        assert "machine learning" in nodes and "deep learning" in nodes
        # D20: punctuation preserved in storage.
        assert "covid-19" in nodes

        # D15: LLM-asserted membership is canonical; counts are real.
        ai = nodes["artificial intelligence"]
        members = {
            m.unit_id: m
            for m in s.query(TopicMember).filter(TopicMember.topic_id == ai.id)
        }
        assert set(members) == {ids["d1"], ids["d2"], ids["d4"]}
        assert all(m.provenance == "llm" for m in members.values())
        assert ai.member_count == 3
        # D22: rank 1 = highest raw member count.
        assert ai.rank == 1
        # Anchors landed (member median in the promoted projection).
        assert ai.anchor_x is not None and ai.anchor_y is not None


def test_harmonization_is_a_fixpoint_and_extraction_is_content_cached(
    S, world, fake_embedder, extract_seam, canon_seam
):
    from shared.database.v2.models import TopicMember, TopicNode, TopicSet

    extract_seam["by_title"] = {
        "d1": ["ai"], "d2": ["ai", "machine learning"],
        "d3": ["climate change"], "d4": ["artificial intelligence"],
    }
    _ingest(S, world, DOCS)
    _fit(S, world)
    ids = _item_ids(S, world)

    _topics_update(S, world, list(ids.values()))
    extract_calls_1 = len(extract_seam["calls"])
    canon_groups_1 = len(canon_seam["groups"])

    with S() as s:
        ts = (
            s.query(TopicSet)
            .filter(
                TopicSet.dataset_id == world["dataset_id"],
                TopicSet.producer == "bottom_up",
                TopicSet.state == "ready",
            )
            .one()
        )
        nodes_before = {
            n.canonical_text: (n.member_count, tuple(sorted(n.aliases or [])))
            for n in s.query(TopicNode).filter(TopicNode.topic_set_id == ts.id)
        }
        members_before = (
            s.query(TopicMember)
            .join(TopicNode, TopicNode.id == TopicMember.topic_id)
            .filter(TopicNode.topic_set_id == ts.id)
            .count()
        )

    # Re-run over the SAME items: extraction comes from the content cache
    # (zero new LLM extract calls), H1 alias memory absorbs every raw
    # topic (zero new canonicalization groups), nothing changes (§7.3).
    result = _topics_update(S, world, list(ids.values()))
    assert len(extract_seam["calls"]) == extract_calls_1
    assert len(canon_seam["groups"]) == canon_groups_1
    assert result["new_canonicals"] == 0 and result["merged"] == 0

    with S() as s:
        nodes_after = {
            n.canonical_text: (n.member_count, tuple(sorted(n.aliases or [])))
            for n in s.query(TopicNode).filter(TopicNode.topic_set_id == ts.id)
        }
        members_after = (
            s.query(TopicMember)
            .join(TopicNode, TopicNode.id == TopicMember.topic_id)
            .filter(TopicNode.topic_set_id == ts.id)
            .count()
        )
    assert nodes_after == nodes_before
    assert members_after == members_before


def test_stream_increment_alias_matches_and_retraction_updates_counts(
    S, world, fake_embedder, extract_seam, canon_seam
):
    from shared.database.v2.models import TopicNode, TopicSet

    # "ai" appears twice, so it INITIATES a merge group (the long-tail
    # rule: a topic seen once may only JOIN a group); the singleton
    # "artificial intelligence" joins it and D18 picks the full form as
    # canonical with "ai" as the alias.
    extract_seam["by_title"] = {
        "d1": ["ai"], "d2": ["ai"],
        "d3": ["climate change"], "d4": ["artificial intelligence"],
    }
    _ingest(S, world, DOCS)
    _fit(S, world)
    ids = _item_ids(S, world)
    _topics_update(S, world, list(ids.values()))
    canon_groups_1 = len(canon_seam["groups"])

    # Day 2: a new item arrives carrying an already-merged alias — H1
    # matches instantly, no blocking, no LLM (§7.4).
    extract_seam["by_title"]["d5"] = ["ai"]
    _ingest(S, world, [("d5", "epsilon doc arriving on day two of stream")])
    _fit(S, world)  # place it (transform)
    ids = _item_ids(S, world)
    result = _topics_update(S, world, [ids["d5"]])
    assert result["matched"] == 1
    assert len(canon_seam["groups"]) == canon_groups_1  # no new LLM groups

    with S() as s:
        ts = (
            s.query(TopicSet)
            .filter(
                TopicSet.dataset_id == world["dataset_id"],
                TopicSet.producer == "bottom_up",
                TopicSet.state == "ready",
            )
            .one()
        )
        ai = (
            s.query(TopicNode)
            .filter(
                TopicNode.topic_set_id == ts.id,
                TopicNode.canonical_text == "artificial intelligence",
            )
            .one()
        )
        assert ai.member_count == 4  # d1, d2, d4, d5

    # Retraction shrinks membership and counts.
    from shared.ingest import upsert_batch
    from shared.database.v2.models import Source

    with S() as s:
        source = s.get(Source, world["source_id"])
        upsert_batch(
            s, source, [], world["space_id"], snapshot=False,
            retractions=["d5"],
        )
    result = _topics_update(S, world, [], retracted=[ids["d5"]])
    assert result["removed_memberships"] >= 1
    with S() as s:
        ai = (
            s.query(TopicNode)
            .filter(
                TopicNode.topic_set_id == ts.id,
                TopicNode.canonical_text == "artificial intelligence",
            )
            .one()
        )
        assert ai.member_count == 3


def test_top_down_producer_is_scoped_and_labels_assign(
    S, world, fake_embedder, extract_seam, canon_seam, monkeypatch
):
    from shared.database.v2.models import TopicMember, TopicNode, TopicSet

    # A bottom-up set exists first — the top-down build must not touch it.
    extract_seam["by_title"] = {"d1": ["ai"], "d2": [], "d3": [], "d4": []}
    _ingest(S, world, DOCS)
    _fit(S, world)
    ids = _item_ids(S, world)
    _topics_update(S, world, list(ids.values()))

    import shared.analysis.topics_top_down as td

    monkeypatch.setattr(
        td, "_llm_label_cluster",
        lambda samples: f"cluster of {len(samples)}",
    )
    from shared.analysis.topics_top_down import topics_top_down

    with S() as s:
        result = topics_top_down(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "settings": {"kmeans_n_clusters": 2},
            },
        )
    assert result["clusters"] == 2

    with S() as s:
        sets = {
            ts.producer: ts
            for ts in s.query(TopicSet).filter(
                TopicSet.dataset_id == world["dataset_id"],
                TopicSet.state == "ready",
            )
        }
        assert set(sets) == {"bottom_up", "top_down"}  # producer-scoped
        td_nodes = (
            s.query(TopicNode)
            .filter(TopicNode.topic_set_id == sets["top_down"].id)
            .all()
        )
        # Every item assigned exactly once, labeled 'assign' (D15: the
        # space-filling assignment never masquerades as LLM membership).
        member_rows = (
            s.query(TopicMember)
            .filter(TopicMember.topic_id.in_([n.id for n in td_nodes]))
            .all()
        )
        assert {m.unit_id for m in member_rows} == set(ids.values())
        assert all(m.provenance == "assign" for m in member_rows)

        # Rebuild retires ONLY the top_down set.
        prior_td = sets["top_down"].id
    with S() as s:
        topics_top_down(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "settings": {"kmeans_n_clusters": 2},
            },
        )
    with S() as s:
        assert s.get(TopicSet, prior_td).state == "retired"
        bu = (
            s.query(TopicSet)
            .filter(
                TopicSet.dataset_id == world["dataset_id"],
                TopicSet.producer == "bottom_up",
            )
            .one()
        )
        assert bu.state == "ready"  # untouched


def test_depth_tree_is_complete_and_labeled(S, world, monkeypatch):
    from shared.analysis.topics_tree import build_depth_tree
    from shared.database.v2.models import EmbeddingSpace, TopicNode, TopicSet

    import shared.analysis.topics_tree as tree_mod

    monkeypatch.setattr(
        tree_mod, "_llm_label_group",
        lambda names: f"umbrella: {sorted(names)[0]}",
    )

    with S() as s:
        space = s.get(EmbeddingSpace, world["space_id"])
        ts = TopicSet(
            dataset_id=world["dataset_id"], producer="bottom_up",
            generation=1, state="ready",
        )
        s.add(ts)
        s.flush()
        # 20 leaves in 4 clear embedding groups.
        for g in range(4):
            for i in range(5):
                base = [0.0, 0.0, 0.0, 0.0]
                base[g] = 1.0
                base[(g + 1) % 4] = 0.05 * i
                s.add(TopicNode(
                    topic_set_id=ts.id,
                    canonical_text=f"g{g}-topic-{i}",
                    level=0,
                    embedding=base,
                    member_count=i + 1,
                ))
        s.commit()
        created = build_depth_tree(s, ts, space)
        assert created >= 2

        leaves = (
            s.query(TopicNode)
            .filter(TopicNode.topic_set_id == ts.id, TopicNode.level == 0)
            .all()
        )
        internal = (
            s.query(TopicNode)
            .filter(TopicNode.topic_set_id == ts.id, TopicNode.level > 0)
            .all()
        )
        by_id = {n.id: n for n in leaves + internal}
        # COMPLETE (§7.5): every leaf reaches the top — nothing discarded
        # (the property the 8×8 hack lacked).
        top_level = max(n.level for n in internal)
        for leaf in leaves:
            node, hops = leaf, 0
            while node.parent_id is not None and hops < 10:
                node = by_id[node.parent_id]
                hops += 1
            assert node.level == top_level or node.parent_id is None
        # Internal labels came from the seam; counts roll up.
        assert all(n.canonical_text.startswith("umbrella:") for n in internal)
        assert sum(n.member_count for n in leaves) == sum(
            n.member_count for n in internal if n.level == top_level
        )


def test_refit_aligns_frame_and_promotion_applies_retention(
    S, world, fake_embedder, monkeypatch
):
    from shared.analysis.generations import project_refit, promote_projection
    from shared.database.v2.models import Projection, ProjectionPoint

    _ingest(S, world, DOCS)
    _fit(S, world)

    with S() as s:
        gen1 = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        gen1_id = gen1.id
        assert (gen1.params or {}).get("fitted_units") == 4
        from shared.analysis.versions import LAYOUT_VERSION

        assert gen1.params.get("layout_version") == LAYOUT_VERSION
        before = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == gen1_id
            )
        }

    # Refit over the same data: PCA is identical up to sign — Procrustes
    # must fold that away, landing the shared units where they were.
    with S() as s:
        result = project_refit(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "generation": 2,
            },
        )
    assert "projection_id" in result and result.get("auto_promoted") is False
    gen2_id = result["projection_id"]

    with S() as s:
        gen2 = s.get(Projection, gen2_id)
        assert gen2.state == "ready"          # D26: no auto-promote
        assert gen2.aligned_to == gen1_id
        assert gen2.drift["shared_units"] == 4
        assert gen2.drift["mean_displacement"] == pytest.approx(0.0, abs=1e-6)
        after = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == gen2_id
            )
        }
        for uid, xy in before.items():
            assert after[uid] == pytest.approx(xy, abs=1e-6)

        # gen1 is still promoted and viewable (coexistence, D8).
        s.refresh(s.get(Projection, gen1_id))
        assert s.get(Projection, gen1_id).state == "promoted"

    # Promote gen2: gen1 steps back to ready. With retention forced to 0
    # kept generations, gen1 then retires and its points are dropped
    # (rows kept for lineage) — D25, configurable.
    monkeypatch.setenv("LATENTLAB_GENERATION_RETENTION", "0")
    monkeypatch.setenv("LATENTLAB_GENERATION_RETENTION_DAYS", "0")
    with S() as s:
        result = promote_projection(s, world["dataset_id"], gen2_id)
        assert gen1_id in result["retired"]
        assert s.get(Projection, gen2_id).state == "promoted"
        gen1 = s.get(Projection, gen1_id)
        assert gen1.state == "retired"
        assert (
            s.query(ProjectionPoint)
            .filter(ProjectionPoint.projection_id == gen1_id)
            .count()
            == 0
        )


def test_drift_trigger_builds_but_does_not_promote(
    S, world, fake_embedder, monkeypatch
):
    from shared.analysis import maybe_enqueue_drift_refit
    from shared.database.v2.models import Job

    _ingest(S, world, DOCS[:2])
    _fit(S, world)  # fitted_units = 2

    # Six more items arrive: 6/8 = 75% post-fit > 50% threshold.
    more = [(f"x{i}", f"late arrival number {i} with distinct words {i}")
            for i in range(6)]
    _ingest(S, world, more)

    # Both producers selected: the refit rebuilds BOTH (it used to read the
    # single topic_mode key and rebuild one).
    both = {"topic_methods": ["bottom_up", "top_down"]}
    with S() as s:
        refit_id = maybe_enqueue_drift_refit(
            s, world["dataset_id"], world["space_id"], both
        )
        assert refit_id is not None
        refit = s.get(Job, refit_id)
        assert refit.kind == "project_refit"
        assert refit.payload["auto_promote"] is False   # D26 default
        assert refit.payload["generation"] == 2
        # D23: every selected producer's rebuild is chained on the refit.
        for kind in ("topics_rebuild", "topics_top_down"):
            rebuild = (
                s.query(Job)
                .filter(
                    Job.dataset_id == world["dataset_id"],
                    Job.kind == kind,
                    Job.state == "queued",
                )
                .one()
            )
            assert refit_id in (rebuild.depends_on or [])

        # Idempotent: a second tick dedupes into the same refit.
        again = maybe_enqueue_drift_refit(
            s, world["dataset_id"], world["space_id"], both
        )
        assert again == refit_id

    # With the per-dataset opt-in, the payload asks for promotion.
    with S() as s:
        from shared.jobs import complete

        complete(s, refit_id)  # clear the active key for a fresh enqueue
    monkeypatch.setenv("LATENTLAB_REFIT_DRIFT_FRACTION", "0.5")
    with S() as s:
        second = maybe_enqueue_drift_refit(
            s, world["dataset_id"], world["space_id"], {"auto_promote": True}
        )
        assert second is not None and second != refit_id
        assert s.get(Job, second).payload["auto_promote"] is True


def test_drift_trigger_builds_the_next_generation_once(S, world, fake_embedder):
    """A generation left unpromoted must not be rebuilt on every sync: the
    refit short-circuits on its generation, but the forced topic rebuild
    chained on it used to run again each time — the whole map relabelled
    every five minutes on a live source that had doubled."""
    from shared.analysis import maybe_enqueue_drift_refit
    from shared.database.v2.models import Job, Projection

    _ingest(S, world, DOCS[:2])
    _fit(S, world)
    _ingest(S, world, [(f"y{i}", f"another late arrival {i} about topic {i}") for i in range(6)])

    with S() as s:
        assert maybe_enqueue_drift_refit(s, world["dataset_id"], world["space_id"], {}) is not None
        # The refit ran and left generation 2 ready, not promoted.
        s.add(Projection(
            dataset_id=world["dataset_id"], space_id=world["space_id"], unit_type="item",
            method="pca", params={"fitted_units": 8}, generation=2, state="ready",
        ))
        for job in s.query(Job).filter(Job.dataset_id == world["dataset_id"],
                                       Job.state.in_(("queued", "running"))):
            job.state = "done"
        s.commit()

    with S() as s:
        assert maybe_enqueue_drift_refit(s, world["dataset_id"], world["space_id"], {}) is None
        assert (
            s.query(Job)
            .filter(Job.dataset_id == world["dataset_id"], Job.state.in_(("queued", "running")))
            .count()
            == 0
        )

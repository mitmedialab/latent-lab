"""v2 serving-plane bridges for the two legacy endpoints that previously
returned nothing for v2-engine datasets:

- /dataset/{id}/keyword-search → serving_v2.get_keyword_match_ids
  (ILIKE over item titles + current-version chunk text, wire ids out)
- /topic/{topic_id} → serving_v2.get_topic_member_wire_ids
  (topic_member rows for the node — and its whole subtree for internal
  nodes — bridged to wire item ids)

Same harness as the redesign suites: live pgvector Postgres via
TEST_DATABASE_URL, skipped otherwise.
"""

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

pytest.importorskip("pgvector")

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


@pytest.fixture(scope="module")
def S(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


DATASET_ID = 4242


def _dataset():
    return types.SimpleNamespace(id=DATASET_ID, settings={"engine": "v2"})


def _mk_item(session, source_id, title, text, lifecycle="active"):
    from shared.database.v2.models import Chunk, ChunkSet, Item

    item = Item(
        dataset_id=DATASET_ID,
        source_id=source_id,
        native_id=f"native-{title}",
        content_hash=f"hash-{title}",
        title=title,
        lifecycle=lifecycle,
    )
    session.add(item)
    session.flush()
    cs = ChunkSet(item_id=item.id, item_version=item.version, strategy="whole")
    session.add(cs)
    session.flush()
    session.add(
        Chunk(
            chunk_set_id=cs.id,
            ordinal=0,
            modality="text",
            text=text,
            content_hash=f"chash-{title}",
        )
    )
    return item


@pytest.fixture(scope="module")
def corpus(S):
    """Three active items + one retracted, plus a stale-version chunk set
    that must not leak matches. Module-scoped: the schema lives for the
    whole module, so a per-test corpus would accumulate duplicate rows and
    break the exact-match assertions."""
    from shared.database.v2.models import Chunk, ChunkSet, Source

    with S() as session:
        source = Source(dataset_id=DATASET_ID, adapter_type="upload")
        session.add(source)
        session.flush()

        whale = _mk_item(session, source.id, "Moby Dick", "Call me Ishmael.")
        climate = _mk_item(
            session, source.id, "Climate report", "Warming oceans and whales."
        )
        retracted = _mk_item(
            session, source.id, "Old whale essay", "whales whales whales",
            lifecycle="retracted",
        )
        plain = _mk_item(session, source.id, "Recipe", "Flour, water, salt.")

        # A chunk set for a superseded version of `plain` containing the
        # needle: current-version filtering must exclude it.
        stale = ChunkSet(item_id=plain.id, item_version=plain.version + 1, strategy="whole")
        session.add(stale)
        session.flush()
        session.add(
            Chunk(
                chunk_set_id=stale.id,
                ordinal=0,
                modality="text",
                text="stale whale text",
                content_hash="chash-stale",
            )
        )
        session.commit()
        ids = {
            "whale": whale.id,
            "climate": climate.id,
            "retracted": retracted.id,
            "plain": plain.id,
        }
    return ids


def test_keyword_matches_title_and_chunk_text(S, corpus):
    import serving_v2

    with S() as session:
        got = serving_v2.get_keyword_match_ids(session, _dataset(), "whale")
    # Title match (Moby Dick? no — "whale" is in climate's chunk text and
    # nowhere in whale-titled rows except the retracted one) — assert
    # exactly: climate matches on chunk text; retracted and stale-version
    # matches are excluded.
    assert got == [serving_v2.to_wire_id(corpus["climate"])]


def test_keyword_matches_are_case_insensitive_and_deduped(S, corpus):
    import serving_v2

    with S() as session:
        got = serving_v2.get_keyword_match_ids(session, _dataset(), "MOBY")
        both = serving_v2.get_keyword_match_ids(session, _dataset(), "l")
    assert got == [serving_v2.to_wire_id(corpus["whale"])]
    # Title + text hits on the same item must not duplicate its id.
    assert len(both) == len(set(both))


def test_keyword_no_match_returns_empty(S, corpus):
    import serving_v2

    with S() as session:
        assert serving_v2.get_keyword_match_ids(session, _dataset(), "zebra") == []


@pytest.fixture(scope="module")
def topic_tree(S, corpus):
    """A two-level tree: root (level 1) → two leaves; members on leaves."""
    from shared.database.v2.models import TopicMember, TopicNode, TopicSet

    with S() as session:
        ts = TopicSet(dataset_id=DATASET_ID, producer="bottom_up", state="ready")
        session.add(ts)
        session.flush()
        root = TopicNode(
            topic_set_id=ts.id, canonical_text="nature", level=1, member_count=2
        )
        session.add(root)
        session.flush()
        leaf_a = TopicNode(
            topic_set_id=ts.id, canonical_text="whales", level=0,
            parent_id=root.id, member_count=1,
        )
        leaf_b = TopicNode(
            topic_set_id=ts.id, canonical_text="climate", level=0,
            parent_id=root.id, member_count=1,
        )
        session.add_all([leaf_a, leaf_b])
        session.flush()
        session.add_all([
            TopicMember(topic_id=leaf_a.id, unit_id=corpus["whale"]),
            TopicMember(topic_id=leaf_b.id, unit_id=corpus["climate"]),
        ])
        session.commit()
        return {"root": root.id, "leaf_a": leaf_a.id, "leaf_b": leaf_b.id}


def test_topic_leaf_members(S, corpus, topic_tree):
    import serving_v2

    with S() as session:
        got = serving_v2.get_topic_member_wire_ids(
            session, serving_v2.to_wire_id(topic_tree["leaf_a"])
        )
    assert got == [serving_v2.to_wire_id(corpus["whale"])]


def test_topic_internal_node_aggregates_subtree(S, corpus, topic_tree):
    import serving_v2

    with S() as session:
        got = serving_v2.get_topic_member_wire_ids(
            session, serving_v2.to_wire_id(topic_tree["root"])
        )
    assert sorted(got) == sorted(
        [serving_v2.to_wire_id(corpus["whale"]),
         serving_v2.to_wire_id(corpus["climate"])]
    )


def test_topic_unknown_node_returns_empty(S, topic_tree):
    import serving_v2

    with S() as session:
        assert serving_v2.get_topic_member_wire_ids(
            session, serving_v2.to_wire_id(999999)
        ) == []

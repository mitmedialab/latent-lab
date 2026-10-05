"""Top-down hierarchy plumbing — regressions from the dataset-635 post-mortem.

A real 4,114-item dataset surfaced as "two giant top-level topics and no
sub-labels on zoom". Four distinct defects conspired:

1. ``compute_min_cluster_size``: the 5(%) default demanded 205-member
   clusters at that size, which HDBSCAN(eom) resolved into 2 mega-clusters
   + 18% noise regardless of real topic structure. Now capped at
   ``clustering.MAX_MIN_CLUSTER_SIZE`` (50).
2. ``run_hierarchical_hdbscan`` lineage keys: parent cluster 0 was falsy
   (``if parent_key else``), collapsing its descendants' lineage and making
   level-2 keys collide with level-1 keys; level-2 ``_parent_key``s were
   ``(parent, cid)`` tuples that never matched the labeler's key map, so
   every level ≥ 2 label was saved with ``parent_label_id=None``. Now every
   cluster is keyed by its lineage path ("1_0", "1_0_3", ...) and
   ``_parent_key`` is exactly the key its parent appears under one level up.
3. ``save_cluster_labels``: ``parent_label_id`` must be honored per label —
   the batch-level kwarg used to stamp the LAST label's parent onto every
   row of the level.
4. ``normalize_cluster_id``: string keys must hash deterministically across
   processes (sha256), not via the salted builtin ``hash()``.

These tests monkeypatch the DB/point loaders — no Postgres, no hdbscan fit.
"""

import hashlib
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import evict_pathless_shared_stubs

# shared.database builds its engine at import; force the local-URL path so
# no Cloud SQL env is demanded. Must precede the processing_server imports.
os.environ.setdefault("DB_LOCAL", "true")

# clustering.py / database.py use processing-server-internal absolute imports
# ("from utils.database import ..."), which resolve only with the
# processing_server directory itself on sys.path.
_PS_DIR = str(Path(__file__).resolve().parents[1] / "processing_server")
if _PS_DIR not in sys.path:
    sys.path.insert(0, _PS_DIR)


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    # Earlier test modules stub shared.* into sys.modules and can leave
    # path-less stubs behind, which would break the real imports below when
    # the whole suite runs in one process. Same pattern as
    # test_bounds_overview / test_data_stream_pagination.
    evict_pathless_shared_stubs()


def _mods():
    """Import the real modules at test time (post-evict), not collection time."""
    from processing_server.utils import clustering
    from processing_server.utils import database as ps_database

    return clustering, ps_database


# ---------------------------------------------------------------------------
# 1. compute_min_cluster_size — percentage floor/cap behavior
# ---------------------------------------------------------------------------

def test_default_pct_is_capped_for_large_datasets():
    clustering, _ = _mods()
    # 5% of 4,114 = 205 — the dataset-635 failure mode. The cap must bind.
    assert clustering.compute_min_cluster_size(4114, {}) == clustering.MAX_MIN_CLUSTER_SIZE


def test_percentage_rules_below_the_cap():
    clustering, _ = _mods()
    assert clustering.compute_min_cluster_size(500, {}) == 25
    assert clustering.compute_min_cluster_size(200, {}) == 10


def test_floor_of_five():
    clustering, _ = _mods()
    assert clustering.compute_min_cluster_size(40, {}) == 5
    assert clustering.compute_min_cluster_size(
        1000, {"hdbscan_min_cluster_size_pct": 0.001}
    ) == 5


def test_small_explicit_pct_is_expressible():
    clustering, _ = _mods()
    assert clustering.compute_min_cluster_size(
        4114, {"hdbscan_min_cluster_size_pct": 0.5}
    ) == 20


def test_cap_binds_even_for_explicit_large_pct():
    clustering, _ = _mods()
    assert clustering.compute_min_cluster_size(
        100_000, {"hdbscan_min_cluster_size_pct": 25}
    ) == clustering.MAX_MIN_CLUSTER_SIZE


# ---------------------------------------------------------------------------
# 2. run_hierarchical_hdbscan — lineage-path keys and parent linkage
# ---------------------------------------------------------------------------

def _cluster(ids):
    ids = list(ids)
    return {
        "member_ids": ids,
        "size": len(ids),
        "centroid_2d": [0.0, 0.0],
        "centroid_embedding": [0.0] * 4,
    }


def _fake_points(dataset_id):
    ids = list(range(1, 81))
    return ids, np.zeros((80, 2)), np.zeros((80, 4))


def _fake_subclustering(points_2d, embeddings_hd, object_ids,
                        settings=None, min_subcluster_size=20):
    """Deterministically split any group of ≥ 20 members into two halves."""
    half = len(object_ids) // 2
    if half < 10:
        return {}
    parts = [object_ids[:half], object_ids[half:]]
    return {i: _cluster(p) for i, p in enumerate(parts)}


def _run_fake_hierarchy(monkeypatch, depth=3):
    clustering, _ = _mods()
    monkeypatch.setattr(clustering, "_get_2d_points_and_embeddings", _fake_points)
    monkeypatch.setattr(clustering, "run_hdbscan_subclustering", _fake_subclustering)
    top = {0: _cluster(range(1, 41)), 1: _cluster(range(41, 81))}
    hierarchy = clustering.run_hierarchical_hdbscan(
        dataset_id=1, top_cluster_info=top,
        settings={"topdown_hierarchy_depth": depth},
    )
    return {lvl: info for lvl, _, info in hierarchy}


def test_hierarchy_levels_and_lineage_path_keys(monkeypatch):
    levels = _run_fake_hierarchy(monkeypatch)
    assert set(levels) == {0, 1, 2}
    assert set(levels[1]) == {"0_0", "0_1", "1_0", "1_1"}
    assert set(levels[2]) == {
        "0_0_0", "0_0_1", "0_1_0", "0_1_1",
        "1_0_0", "1_0_1", "1_1_0", "1_1_1",
    }


def test_level1_parent_keys_include_falsy_cluster_zero(monkeypatch):
    # Regression: `if parent_key else` treated top-level cluster 0 as a root,
    # orphaning its whole subtree.
    levels = _run_fake_hierarchy(monkeypatch)
    assert levels[1]["0_0"]["_parent_key"] == 0
    assert levels[1]["0_1"]["_parent_key"] == 0
    assert levels[1]["1_0"]["_parent_key"] == 1
    assert levels[1]["1_1"]["_parent_key"] == 1


def test_level2_parent_keys_resolve_against_level1(monkeypatch):
    # Regression: level-2 `_parent_key`s were (parent, cid) tuples that never
    # matched the labeler's {saved key → label id} map — every L2+ label got
    # parent_label_id=None in the DB.
    levels = _run_fake_hierarchy(monkeypatch)
    for key, info in levels[2].items():
        assert info["_parent_key"] in levels[1], (
            f"level-2 cluster {key!r} has parent {info['_parent_key']!r} "
            "that is not a level-1 key"
        )
        assert key.startswith(f"{info['_parent_key']}_")


def test_no_key_collisions_across_levels(monkeypatch):
    # Regression: cluster-0 descendants collapsed to bare "j_cid" keys at
    # level 2, colliding with level-1 keys (same string → same stored
    # cluster_id at two levels with different labels).
    levels = _run_fake_hierarchy(monkeypatch)
    assert not (set(levels[1]) & set(levels[2]))


def test_members_stay_within_parent(monkeypatch):
    levels = _run_fake_hierarchy(monkeypatch)
    for key, info in levels[2].items():
        parent = levels[1][info["_parent_key"]]
        assert set(info["member_ids"]) <= set(parent["member_ids"])


# ---------------------------------------------------------------------------
# 3. save_cluster_labels — per-label parent_label_id
# ---------------------------------------------------------------------------

class _FakeSession:
    def __init__(self):
        self.added = []
        self._next_id = 100

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        for obj in self.added:
            if obj.id is None:
                obj.id = self._next_id
                self._next_id += 1

    def commit(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_parent_label_id_is_per_label(monkeypatch):
    # Regression: the batch-level parent_label_id kwarg stamped the last
    # label's parent onto every row of the level (dataset 635: all 8 level-1
    # labels pointed at one parent; all 15 level-2 labels at None).
    _, ps_database = _mods()
    fake = _FakeSession()
    monkeypatch.setattr(ps_database, "get_database", lambda: iter([fake]))
    created = ps_database.save_cluster_labels(
        1, "hdbscan",
        [
            {"cluster_id": "0_0", "label": "a", "parent_label_id": 11},
            {"cluster_id": "0_1", "label": "b", "parent_label_id": 12},
            {"cluster_id": "1_0", "label": "c", "parent_label_id": None},
        ],
        hierarchy_level=1,
    )
    assert [obj.parent_label_id for obj in fake.added] == [11, 12, None]
    assert len(created) == 3


def test_batch_parent_still_fills_labels_without_per_label_value(monkeypatch):
    _, ps_database = _mods()
    fake = _FakeSession()
    monkeypatch.setattr(ps_database, "get_database", lambda: iter([fake]))
    ps_database.save_cluster_labels(
        1, "hdbscan",
        [{"cluster_id": 3, "label": "x"}],
        hierarchy_level=1,
        parent_label_id=42,
    )
    assert fake.added[0].parent_label_id == 42


# ---------------------------------------------------------------------------
# 4. normalize_cluster_id — deterministic, collision-free int mapping
# ---------------------------------------------------------------------------

def test_int_and_numeric_strings_pass_through():
    _, ps_database = _mods()
    assert ps_database.normalize_cluster_id(7) == 7
    assert ps_database.normalize_cluster_id("12") == 12
    assert ps_database.normalize_cluster_id(-1) == -1
    assert ps_database.normalize_cluster_id("-1") == -1


def test_string_keys_hash_deterministically():
    _, ps_database = _mods()
    # Pinned to the sha256 construction: Python's builtin hash() is salted
    # per process (PYTHONHASHSEED), so ids minted with it change every run.
    expected = int.from_bytes(
        hashlib.sha256(b"1_0").digest()[:8], "big"
    ) % (10**9)
    assert ps_database.normalize_cluster_id("1_0") == expected
    assert ps_database.normalize_cluster_id("1_0") == ps_database.normalize_cluster_id("1_0")


def test_distinct_lineage_paths_get_distinct_ids():
    _, ps_database = _mods()
    keys = ["0_0", "0_1", "1_0", "1_1", "1_0_0", "1_0_1", "0_1_0", "0_0_1"]
    ids = [ps_database.normalize_cluster_id(k) for k in keys]
    assert len(set(ids)) == len(ids)
    assert all(0 <= i < 10**9 for i in ids)


# ---------------------------------------------------------------------------
# 5. purge_dataset_derived_content — CSV full re-runs rebuild from clean slate
# ---------------------------------------------------------------------------

def test_purge_clears_all_derived_rows_but_keeps_dataset(monkeypatch):
    # Regression: POST /dataset/{id}/reprocess on a CSV dataset re-inserted
    # every object without deleting the previous generation (dataset 635 went
    # 4,114 → 7,716 objects, every title twice). The purge must cover every
    # derived table, thread reducer_ids into the reducer-scoped removals, and
    # never touch the dataset row itself.
    _, ps_database = _mods()
    calls = []

    def record(name, ret=None):
        def _f(*args, **kwargs):
            calls.append((name, args))
            return ret
        return _f

    monkeypatch.setattr(ps_database, "remove_metadata_table", record("metadata"))
    monkeypatch.setattr(
        ps_database, "remove_all_reducer_associations_from_database",
        record("reducer_assoc", ret=[7, 8]),
    )
    monkeypatch.setattr(ps_database, "remove_all_reduced_objects_from_database", record("reduced_objects"))
    monkeypatch.setattr(ps_database, "remove_all_reduced_topics_from_database", record("reduced_topics"))
    monkeypatch.setattr(ps_database, "remove_all_reducers_from_database", record("reducers"))
    monkeypatch.setattr(ps_database, "remove_all_topic_associations_from_database", record("topic_assoc"))
    monkeypatch.setattr(ps_database, "remove_all_csv_data_for_dataset", record("csv_data"))
    monkeypatch.setattr(ps_database, "remove_all_objects_from_database", record("objects"))
    monkeypatch.setattr(ps_database, "remove_all_topics_from_database", record("topics"))
    monkeypatch.setattr(ps_database, "remove_all_cluster_labels_from_database", record("cluster_labels"))
    monkeypatch.setattr(ps_database, "remove_dataset_from_database", record("DATASET_ROW"))

    ps_database.purge_dataset_derived_content(635)

    names = [n for n, _ in calls]
    assert "DATASET_ROW" not in names, "purge must keep the dataset row"
    assert set(names) == {
        "metadata", "reducer_assoc", "reduced_objects", "reduced_topics",
        "reducers", "topic_assoc", "csv_data", "objects", "topics",
        "cluster_labels",
    }
    # Reducer-scoped removals receive the ids returned by the association pass.
    assert dict(calls)["reduced_objects"] == (635, [7, 8])
    assert dict(calls)["reduced_topics"] == ([7, 8],)
    assert dict(calls)["reducers"] == ([7, 8],)
    # Objects must be deleted AFTER their dependents (reduced rows,
    # associations, csv_data) to avoid FK violations.
    assert names.index("objects") > names.index("reduced_objects")
    assert names.index("objects") > names.index("topic_assoc")
    assert names.index("objects") > names.index("csv_data")

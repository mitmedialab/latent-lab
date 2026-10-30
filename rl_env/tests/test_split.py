from env.split import split_objects_by_cluster
from fixtures.synthetic_dataset import seed_clustered_objects


def test_no_cluster_is_split_across_train_and_test(session):
    seed_clustered_objects(
        session,
        dataset_id=1,
        cluster_sizes={0: 10, 1: 10, 2: 10, 3: 10, 4: 10},
    )

    result = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.2, seed=42)

    assert set(result.train_object_ids).isdisjoint(result.test_object_ids)
    assert len(result.test_object_ids) + len(result.train_object_ids) == 50

    # Every test object's cluster must be entirely in the test set --
    # no cluster may contribute to both sides.
    from shared.database.database import Object

    cluster_of = {
        obj.id: obj.kmeans_cluster
        for obj in session.query(Object).filter(Object.dataset_id == 1).all()
    }
    test_clusters_seen = {cluster_of[oid] for oid in result.test_object_ids}
    train_clusters_seen = {cluster_of[oid] for oid in result.train_object_ids}
    assert test_clusters_seen.isdisjoint(train_clusters_seen)


def test_split_targets_requested_fraction(session):
    seed_clustered_objects(
        session,
        dataset_id=1,
        cluster_sizes={i: 10 for i in range(10)},  # 10 clusters of 10 = 100 objects
    )

    result = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.2, seed=1)

    # Whole-cluster granularity means we can't hit exactly 20/100, but
    # it should land close given clusters are a uniform size here.
    assert 10 <= len(result.test_object_ids) <= 30


def test_unclustered_objects_always_go_to_train(session):
    seed_clustered_objects(
        session,
        dataset_id=1,
        cluster_sizes={0: 10, 1: 10},
        unclustered_count=5,
    )

    result = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.5, seed=7)

    unclustered_ids = set(range(21, 26))  # ids 21-25 per seed_clustered_objects' ordering
    assert unclustered_ids.issubset(set(result.train_object_ids))
    assert unclustered_ids.isdisjoint(set(result.test_object_ids))


def test_split_is_deterministic_for_a_fixed_seed(session):
    seed_clustered_objects(session, dataset_id=1, cluster_sizes={0: 5, 1: 5, 2: 5, 3: 5})

    first = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.25, seed=99)
    second = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.25, seed=99)

    assert first.test_object_ids == second.test_object_ids
    assert first.train_object_ids == second.train_object_ids


def test_hdbscan_cluster_field_is_supported(session):
    seed_clustered_objects(
        session,
        dataset_id=1,
        cluster_sizes={0: 10, 1: 10},
        cluster_field="hdbscan_cluster",
    )

    result = split_objects_by_cluster(
        session, dataset_id=1, cluster_field="hdbscan_cluster", test_fraction=0.5, seed=3
    )
    assert len(result.test_object_ids) + len(result.train_object_ids) == 20
    assert set(result.train_object_ids).isdisjoint(result.test_object_ids)


def test_different_dataset_ids_are_isolated(session):
    seed_clustered_objects(session, dataset_id=1, cluster_sizes={0: 10}, start_id=1)
    seed_clustered_objects(session, dataset_id=2, cluster_sizes={0: 10}, start_id=101)

    result = split_objects_by_cluster(session, dataset_id=1, test_fraction=0.5, seed=1)
    all_ids = set(result.train_object_ids) | set(result.test_object_ids)
    assert all_ids == set(range(1, 11))

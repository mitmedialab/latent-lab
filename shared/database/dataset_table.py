import random
import time
from collections import deque

from sqlalchemy.orm import Session
from sqlalchemy import func, text

from ..utils.logging import get_logger

logger = get_logger()

from .database import (
    Dataset,
    ReducedObject,
    ReducedTopic,
    Reducer,
    ClusterLabel,
    reducer_association_table,
    topic_association_table,
    Object,
    Topic,
)
from .base_table import BaseTable


def _topic_first_order(rows):
    """Return a topic-first permutation of reduced-object ids.

    ``rows`` is a list of ``(id, x, y, kmeans_cluster, hdbscan_cluster)``
    tuples (or SQLAlchemy Row objects — both support index access). Groups
    rows into buckets by cluster label, preferring ``hdbscan_cluster`` when
    any row has it populated, else ``kmeans_cluster``, else a single
    implicit bucket. ``-1`` (HDBSCAN noise) is just another bucket key.

    Within a real cluster bucket, members are sorted by ascending distance
    to that bucket's own centroid (mean of its members' x/y) — nearest
    first. When there is only one bucket overall — no clustering info at
    all, or every populated cluster column collapses to a single distinct
    label (e.g. all HDBSCAN noise, or k-means with k=1) — members are
    shuffled instead: sorting that whole bucket by distance to its one
    centroid would resurrect the center-out ordering this project already
    rejected (see the 2026-07-06 design doc) for showing the dataset's
    silhouette last instead of first.

    Buckets are then round-robined in a once-shuffled order — each round
    takes the next (nearest-unclaimed, or random for the single-bucket
    case) member from every bucket still non-empty — so every prefix of
    the returned list samples proportionally from every cluster. A bucket
    that empties out simply drops from the rotation; no explicit
    size-weighting is needed.
    """
    if not rows:
        return []

    use_hdbscan = any(r[4] is not None for r in rows)
    use_kmeans = not use_hdbscan and any(r[3] is not None for r in rows)

    buckets = {}
    for row in rows:
        if use_hdbscan:
            key = row[4]
        elif use_kmeans:
            key = row[3]
        else:
            key = None
        buckets.setdefault(key, []).append(row)

    multi_cluster = len(buckets) > 1

    queues = []
    for members in buckets.values():
        if multi_cluster:
            cx = sum(r[1] for r in members) / len(members)
            cy = sum(r[2] for r in members) / len(members)
            members.sort(key=lambda r: (r[1] - cx) ** 2 + (r[2] - cy) ** 2)
        else:
            random.shuffle(members)
        queues.append(deque(r[0] for r in members))

    random.shuffle(queues)

    result = []
    active = [q for q in queues if q]
    while active:
        next_active = []
        for q in active:
            result.append(q.popleft())
            if q:
                next_active.append(q)
        active = next_active
    return result


class DatasetTable(BaseTable):
    def __init__(self):
        super().__init__(Dataset)

    def get_all_public_records(self, db: Session):
        return db.query(Dataset).filter(Dataset.public == True).all()

    def get_record_by_slug(self, db: Session, slug):
        return db.query(Dataset).filter(Dataset.slug == slug).first()

    def get_all_pending_records(self, db: Session):
        return (
            db.query(Dataset)
            .filter(Dataset.status == "pending")
            .order_by(Dataset.created_at)
            .all()
        )

    def get_all_error_records(self, db: Session):
        return (
            db.query(Dataset)
            .filter(Dataset.status == "error")
            .order_by(Dataset.created_at)
            .all()
        )

    def get_all_paused_records(self, db: Session):
        return (
            db.query(Dataset)
            .filter(Dataset.status == "paused")
            .order_by(Dataset.created_at)
            .all()
        )

    def get_all_processing_records(self, db: Session):
        return (
            db.query(Dataset)
            .filter(Dataset.status == "processing")
            .order_by(Dataset.created_at)
            .all()
        )

    def get_all_live_folder_datasets(self, db: Session):
        return (
            db.query(Dataset)
            .filter(Dataset.data_type == "live_folder")
            .filter(Dataset.status.in_(["complete", "processing", "updating"]))
            .all()
        )

    def get_all_reduced_objects(self, db: Session, dataset, reducer):
        return (
            db.query(ReducedObject)
            .filter(ReducedObject.dataset == dataset)
            .filter(ReducedObject.reducer == reducer)
            .all()
        )

    def count_missing_stream_order(self, db: Session, dataset, reducer) -> int:
        """Number of reduced_object rows still lacking a stream_order.

        Cheap (served by the (dataset_id, reducer_id, stream_order)
        composite index). 0 means the stream-order backfill is complete and
        stream_order paging is safe to use.
        """
        return (
            db.query(func.count(ReducedObject.id))
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
                ReducedObject.stream_order.is_(None),
            )
            .scalar()
            or 0
        )

    # Rows per UPDATE statement in the stream_order bulk write. ~12 bytes of
    # SQL text per row keeps each statement around 120 KB.
    STREAM_ORDER_WRITE_CHUNK = 10_000

    def _bulk_write_stream_order(self, db: Session, mappings) -> int:
        """Write id → stream_order pairs in a handful of statements.

        pg8000's executemany is a Python loop — one network round trip per
        row — which turned the ORM bulk_update_mappings path into minutes of
        wall clock against Cloud SQL (~2-3 ms RTT x tens of thousands of
        rows). Instead, join against an inline VALUES list:

            UPDATE reduced_object SET stream_order = v.column2
            FROM (VALUES (id, so), ...) AS v
            WHERE reduced_object.id = v.column1

        The bare column1/column2 names are what both PostgreSQL and SQLite
        (3.33+) assign to unaliased VALUES columns, so the same statement
        runs in production and in the unit suite. Values are interpolated as
        literals — both are server-generated integers, and int() coercion
        guards the type. Returns the number of statements issued.
        """
        statements = 0
        chunk_size = self.STREAM_ORDER_WRITE_CHUNK
        for start in range(0, len(mappings), chunk_size):
            chunk = mappings[start : start + chunk_size]
            values_sql = ",".join(
                f"({int(m['id'])},{int(m['stream_order'])})" for m in chunk
            )
            db.execute(
                text(
                    "UPDATE reduced_object SET stream_order = v.column2 "
                    f"FROM (VALUES {values_sql}) AS v "
                    "WHERE reduced_object.id = v.column1"
                )
            )
            statements += 1
        return statements

    def ensure_stream_order(self, db: Session, dataset, reducer, blocking=True) -> None:
        """Backfill reduced_object.stream_order for (dataset, reducer).

        Assigns a topic-first permutation (see _topic_first_order) to rows
        whose stream_order is NULL: points are grouped by cluster label,
        each group ordered nearest-to-its-own-centroid-first, then
        round-robined so every prefix of the stream samples proportionally
        from every major cluster. Idempotent: no-ops once every row is
        numbered. Called lazily from the read endpoints so existing
        datasets need no reprocessing.

        Concurrency: on PostgreSQL a transaction-scoped advisory lock keyed
        on (dataset_id, reducer_id) serialises concurrent backfills of the
        same dataset (e.g. a double-clicked tile firing two SSR renders).
        With ``blocking=True`` the loser waits, re-checks, sees no NULL
        rows, and no-ops instead of redoing the whole write. Background
        callers pass ``blocking=False``: if another worker already holds
        the lock they return immediately instead of queuing up — each
        waiter would otherwise sit on a pooled DB connection for the whole
        backfill.
        """
        missing = self.count_missing_stream_order(db, dataset, reducer)
        if not missing:
            return

        if db.get_bind().dialect.name == "postgresql":
            if blocking:
                db.execute(
                    text("SELECT pg_advisory_xact_lock(:d, :r)"),
                    {"d": dataset.id, "r": reducer.id},
                )
            else:
                acquired = db.execute(
                    text("SELECT pg_try_advisory_xact_lock(:d, :r)"),
                    {"d": dataset.id, "r": reducer.id},
                ).scalar()
                if not acquired:
                    return

        # Re-read under the lock: a concurrent backfill may have completed
        # (and committed) while we waited.
        t_select = time.time()
        rows = (
            db.query(
                ReducedObject.id,
                ReducedObject.x,
                ReducedObject.y,
                ReducedObject.kmeans_cluster,
                ReducedObject.hdbscan_cluster,
            )
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
                ReducedObject.stream_order.is_(None),
            )
            .all()
        )
        if not rows:
            db.commit()  # release the advisory lock
            return
        # Continue numbering after any rows already assigned (e.g. a partial
        # prior backfill), so the final set is still a gapless 1..n.
        existing_max = (
            db.query(func.max(ReducedObject.stream_order))
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .scalar()
            or 0
        )
        t_permute = time.time()
        ordered_ids = _topic_first_order(rows)
        mappings = [
            {"id": rid, "stream_order": existing_max + i + 1}
            for i, rid in enumerate(ordered_ids)
        ]
        t_write = time.time()
        statements = self._bulk_write_stream_order(db, mappings)
        db.commit()
        logger.info(
            f"[stream-backfill] dataset={dataset.id} reducer={reducer.id} "
            f"rows={len(rows)} statements={statements} "
            f"select={int((t_permute - t_select) * 1000)}ms "
            f"permute={int((t_write - t_permute) * 1000)}ms "
            f"write={int((time.time() - t_write) * 1000)}ms"
        )

    # Columns the map needs per point (``/data?sort=stream&fields=map``).
    # Everything ``reduced_object_to_dict`` serialises except the two JSON
    # blobs (``sister_points`` / ``centroid_point``) the map never reads.
    # Selected as plain columns — no ORM hydration — because a 100k-point
    # stream serialises every row exactly once and the identity map is pure
    # overhead there.
    # Bounds are awaited during SSR: bound the distinct cluster records the
    # overview may ship (each carries up to three topic strings).
    OVERVIEW_CLUSTER_CAP = 500

    STREAM_MAP_COLUMNS = (
        "id", "x", "y", "title", "group", "date", "cluster_topic",
        "kmeans_cluster", "hdbscan_cluster", "kmeans_cluster_topic",
        "hdbscan_cluster_topic", "sisters", "dataset_id", "object_id",
        "reducer_id",
    )

    @staticmethod
    def _stream_key_and_filters(dataset, reducer, by_stream_order, after, until):
        """Ordering key + WHERE clauses shared by the stream readers.

        ``after`` / ``until`` bound the KEY (exclusive / inclusive): the
        page is ``key in (after, until]``. With the gapless topic-first
        ``stream_order`` this is keyset pagination the client can plan
        ahead (range k covers ``(k*size, (k+1)*size]``) and fetch
        concurrently, and it stays an O(page) index range scan at any
        depth — ``OFFSET n`` walks and discards n index entries + heap
        tuples first, which is what made the tail of a 100k-point stream
        cost ~30 ms per page before the page itself.
        """
        key = ReducedObject.stream_order if by_stream_order else ReducedObject.id
        conds = [
            ReducedObject.dataset_id == dataset.id,
            ReducedObject.reducer_id == reducer.id,
        ]
        if after is not None:
            conds.append(key > int(after))
        if until is not None:
            conds.append(key <= int(until))
        return key, conds

    def get_stream_page(
        self, db: Session, dataset, reducer, limit, offset, by_stream_order=True,
        after=None, until=None,
    ):
        """Return one page of reduced objects in a stable streaming order.

        ``by_stream_order=True`` pages by the topic-first stream_order
        (caller must know the backfill is complete — see
        count_missing_stream_order). ``False`` pages by primary key: the
        deterministic fallback used while a large dataset's backfill runs
        in the background, so streaming never blocks on it.

        Two paging modes on top of that ordering:

        * ``offset`` (legacy): indexed ORDER BY + LIMIT/OFFSET. Correct at
          any depth but O(offset) per page.
        * ``after`` / ``until`` (keyset range): ``key in (after, until]``
          — O(page) at any depth; ``offset`` is ignored when ``after`` is
          given. See ``_stream_key_and_filters``.
        """
        key, conds = self._stream_key_and_filters(
            dataset, reducer, by_stream_order, after, until
        )
        q = db.query(ReducedObject).filter(*conds).order_by(key)
        if offset and after is None:
            q = q.offset(offset)
        if limit is not None:
            q = q.limit(limit)
        return q.all()

    def get_stream_page_map_rows(
        self, db: Session, dataset, reducer, limit, offset, by_stream_order=True,
        after=None, until=None,
    ):
        """``get_stream_page`` for the map: plain dict rows carrying only
        ``STREAM_MAP_COLUMNS`` (same keys as ``reduced_object_to_dict``,
        ``kmeans_cluster`` on the wire as ``cluster``), read as a column
        query instead of hydrated ORM objects."""
        key, conds = self._stream_key_and_filters(
            dataset, reducer, by_stream_order, after, until
        )
        cols = [getattr(ReducedObject, name) for name in self.STREAM_MAP_COLUMNS]
        q = db.query(*cols).filter(*conds).order_by(key)
        if offset and after is None:
            q = q.offset(offset)
        if limit is not None:
            q = q.limit(limit)
        rows = []
        for r in q.all():
            (
                rid, x, y, title, group, date, cluster_topic, kmeans_cluster,
                hdbscan_cluster, kmeans_cluster_topic, hdbscan_cluster_topic,
                sisters, dataset_id, object_id, reducer_id,
            ) = r
            rows.append({
                "id": rid,
                "x": x,
                "y": y,
                "title": title,
                "group": group,
                "date": date.isoformat() if date else None,
                "cluster_topic": cluster_topic,
                "cluster": kmeans_cluster,
                "hdbscan_cluster": hdbscan_cluster,
                "kmeans_cluster_topic": kmeans_cluster_topic,
                "hdbscan_cluster_topic": hdbscan_cluster_topic,
                "sisters": sisters,
                "dataset_id": dataset_id,
                "object_id": object_id,
                "reducer_id": reducer_id,
            })
        return rows

    # json_build_object key → column, in wire order; same keys as
    # get_stream_page_map_rows (kmeans_cluster on the wire as "cluster").
    _STREAM_MAP_JSON_PAIRS = (
        ("id", "id"), ("x", "x"), ("y", "y"), ("title", "title"),
        ("group", '"group"'), ("date", "date"), ("cluster_topic", "cluster_topic"),
        ("cluster", "kmeans_cluster"), ("hdbscan_cluster", "hdbscan_cluster"),
        ("kmeans_cluster_topic", "kmeans_cluster_topic"),
        ("hdbscan_cluster_topic", "hdbscan_cluster_topic"), ("sisters", "sisters"),
        ("dataset_id", "dataset_id"), ("object_id", "object_id"),
        ("reducer_id", "reducer_id"),
    )

    def get_stream_page_map_json(
        self, db: Session, dataset, reducer, limit, offset, by_stream_order=True,
        after=None, until=None,
    ):
        """The ``get_stream_page_map_rows`` page already serialised as a JSON
        array (text), built by PostgreSQL's ``json_agg`` — or ``None`` on any
        other dialect, where the caller falls back to the Python rows.

        Why: with pg8000 every row of a page is parsed into Python tuples,
        turned into a dict and re-encoded by ``json.dumps`` — ~2 s of
        app-server CPU per 100k-point load, all under the GIL, so two
        people opening a map at once halve each other's throughput. Letting
        Postgres emit the exact same document costs it a few ms per page
        and leaves Python one string to gzip (~0.4 s per load, measured).
        Timestamps render as ISO 8601 like ``datetime.isoformat()``; floats
        as shortest round-trip decimals.
        """
        if db.get_bind().dialect.name != "postgresql":
            return None
        key = "stream_order" if by_stream_order else "id"
        conds = ["dataset_id = :dataset_id", "reducer_id = :reducer_id"]
        params = {"dataset_id": int(dataset.id), "reducer_id": int(reducer.id)}
        if after is not None:
            conds.append(f"{key} > :after")
            params["after"] = int(after)
        if until is not None:
            conds.append(f"{key} <= :until")
            params["until"] = int(until)
        page_sql = (
            f"SELECT * FROM reduced_object WHERE {' AND '.join(conds)} "
            f"ORDER BY {key}"
        )
        if limit is not None:
            page_sql += " LIMIT :limit"
            params["limit"] = int(limit)
        if offset and after is None:
            page_sql += " OFFSET :offset"
            params["offset"] = int(offset)
        pairs = ", ".join(f"'{k}', {col}" for k, col in self._STREAM_MAP_JSON_PAIRS)
        sql = (
            f"SELECT coalesce(json_agg(json_build_object({pairs}) ORDER BY {key}), "
            f"'[]')::text FROM ({page_sql}) AS page"
        )
        return db.execute(text(sql), params).scalar()

    def get_stream_center(self, db: Session, dataset, reducer):
        """``(median_x, median_y)`` of the reduced objects — the point the
        client frames the map on. The median is robust to the UMAP halo
        outliers that drag the mean; computing it here (one indexed
        ``percentile_cont`` on PostgreSQL) means the client no longer
        sorts every loaded point on every streamed chunk to find it.
        Returns ``(None, None)`` for an empty (dataset, reducer)."""
        conds = [
            ReducedObject.dataset_id == dataset.id,
            ReducedObject.reducer_id == reducer.id,
        ]
        if db.get_bind().dialect.name == "postgresql":
            row = (
                db.query(
                    func.percentile_cont(0.5).within_group(ReducedObject.x),
                    func.percentile_cont(0.5).within_group(ReducedObject.y),
                )
                .filter(*conds)
                .one()
            )
            if row[0] is None or row[1] is None:
                return None, None
            return float(row[0]), float(row[1])
        # Other dialects (the SQLite unit suite): a Python median.
        xs = sorted(v for (v,) in db.query(ReducedObject.x).filter(*conds))
        ys = sorted(v for (v,) in db.query(ReducedObject.y).filter(*conds))
        if not xs:
            return None, None

        def _median(vals):
            mid = len(vals) // 2
            if len(vals) % 2:
                return float(vals[mid])
            return float((vals[mid - 1] + vals[mid]) / 2)

        return _median(xs), _median(ys)

    def build_overview(
        self, db: Session, dataset, reducer, limit=1000, by_stream_order=True,
        with_clusters=False,
    ):
        """Return the first `limit` points as [id, x, y] triples.

        Positions only — feeds the first-paint overview cloud. Ordering must
        match the ordering the /data stream will use (the client replaces
        overview points with streamed points index-for-index), so the caller
        passes the same by_stream_order flag it will use for paging.

        ``with_clusters=True`` returns ``(points, clusters)`` instead, where
        each point is ``[id, x, y, c]`` and ``c`` indexes ``clusters`` — a
        list of distinct cluster records with the same keys the streamed
        rows carry (``cluster`` = kmeans id, ``hdbscan_cluster``,
        ``cluster_topic``, ``kmeans_cluster_topic``,
        ``hdbscan_cluster_topic``). The client colours the overview
        placeholders from these the way it colours real points, instead of
        drawing them black for lack of a category (the "black dots" of the
        first paint). One small int per point keeps the bounds payload —
        awaited during SSR — about the size of the bare triples.
        """
        cols = [ReducedObject.id, ReducedObject.x, ReducedObject.y]
        if with_clusters:
            cols += [
                ReducedObject.kmeans_cluster,
                ReducedObject.hdbscan_cluster,
                ReducedObject.cluster_topic,
                ReducedObject.kmeans_cluster_topic,
                ReducedObject.hdbscan_cluster_topic,
            ]
        rows = (
            db.query(*cols)
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .order_by(
                ReducedObject.stream_order if by_stream_order else ReducedObject.id
            )
            .limit(limit)
            .all()
        )
        if not with_clusters:
            return [[r.id, r.x, r.y] for r in rows]

        clusters = []
        index_of = {}
        points = []
        for r in rows:
            sig = (
                r.kmeans_cluster, r.hdbscan_cluster, r.cluster_topic,
                r.kmeans_cluster_topic, r.hdbscan_cluster_topic,
            )
            c = index_of.get(sig)
            if c is None and len(clusters) >= self.OVERVIEW_CLUSTER_CAP:
                # Pathological label combinations: beyond the cap a point
                # carries no record (null) and renders in the loading
                # colour until its real row arrives.
                points.append([r.id, r.x, r.y, None])
                continue
            if c is None:
                c = len(clusters)
                index_of[sig] = c
                clusters.append({
                    "cluster": r.kmeans_cluster,
                    "hdbscan_cluster": r.hdbscan_cluster,
                    "cluster_topic": r.cluster_topic,
                    "kmeans_cluster_topic": r.kmeans_cluster_topic,
                    "hdbscan_cluster_topic": r.hdbscan_cluster_topic,
                })
            points.append([r.id, r.x, r.y, c])
        return points, clusters

    def get_all_reduced_topics(self, db: Session, dataset, reducer):
        return (
            db.query(ReducedTopic)
            .filter(ReducedTopic.dataset == dataset)
            .filter(ReducedTopic.reducer == reducer)
            .all()
        )

    def get_primary_reducer(self, db: Session, dataset):
        # Variant reducers (concept projections) live in reducer_association_table too,
        # tagged via Reducer.projection_variant_metadata. The primary reducer is the
        # one whose projection_variant_metadata is NULL. Full retrain leaves exactly
        # one, but datasets processed before that cleanup existed can still carry
        # several — order by newest so the most recent retrain's layout wins instead
        # of an arbitrary (in practice the oldest) one.
        return (
            db.query(Reducer)
            .join(reducer_association_table)
            .filter(reducer_association_table.c.dataset_id == dataset.id)
            .filter(Reducer.projection_variant_metadata.is_(None))
            .group_by(Reducer.id)
            .order_by(Reducer.id.desc())
            .first()
        )

    def delete_dataset(self, db: Session, dataset):
        reducer_ids = (
            db.query(Reducer.id)
            .join(reducer_association_table)
            .filter(reducer_association_table.c.dataset_id == dataset.id)
            .all()
        )
        reducer_ids = [rid[0] for rid in reducer_ids]

        db.query(reducer_association_table).filter(
            reducer_association_table.c.dataset_id == dataset.id
        ).delete()

        db.query(ReducedObject).filter(
            ReducedObject.reducer_id.in_(reducer_ids)
        ).delete()

        db.query(ReducedTopic).filter(
            ReducedTopic.reducer_id.in_(reducer_ids)
        ).delete()

        object_ids = (
            db.query(Object.id).filter(Object.dataset_id == dataset.id).all()
        )
        object_ids = [oid[0] for oid in object_ids]

        db.query(topic_association_table).filter(
            topic_association_table.c.object_id.in_(object_ids)
        ).delete()

        db.query(Object).filter(Object.dataset_id == dataset.id).delete()
        db.query(Topic).filter(Topic.dataset_id == dataset.id).delete()
        db.query(ClusterLabel).filter(ClusterLabel.dataset_id == dataset.id).delete()
        db.query(Reducer).filter(Reducer.id.in_(reducer_ids)).delete()

        db.delete(dataset)

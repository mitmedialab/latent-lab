"""Compute DTW success-spine alignment scores for a chunked dataset.

Motivation: in the sisters view, trajectories (sister groups — e.g. one
SWE-agent trace chunked into steps) drawn at their UMAP positions tangle
into spaghetti. To lay them out as near-linear strands that diverge only
when a step behaves unlike a typical successful run, each chunk needs
two numbers: where it sits within its own trajectory, and how far it
deviates from what successful trajectories do at that point.

For every sister group (trajectory) in the dataset this script computes:

  traj_step      — the chunk's normalized position within its trajectory,
                   0.0 (first chunk) → 1.0 (last chunk); 0.5 for
                   single-chunk trajectories.
  traj_deviation — cosine distance between the chunk's embedding and its
                   DTW-matched point(s) on the "success spine" (see
                   below). ~0 for steps that look like typical success
                   behavior; grows as the step departs from it.
  traj_spine_pos — normalized spine position [0,1] the chunk aligned to
                   (useful to spot stalling: many chunks pinned to the
                   same spine position).
  traj_outcome   — the trajectory's majority outcome label, copied onto
                   every chunk (handy for Color By).

The success spine is the per-step mean embedding of the reference
("success") trajectories: reference chunks are bucketed into --spine-bins
bins by normalized step, averaged, unit-normalized, and empty bins are
linearly interpolated. Every trajectory's chunk-embedding sequence is
then aligned to the spine with dynamic time warping (cost = cosine
distance) so trajectories of different lengths compare fairly, and each
chunk's deviation is the minimum cost among the spine bins its DTW path
matched.

Values land as columns in the dataset's dynamic ``metadata-table-<id>``,
so the client's Color By / Size By / Metadata Filters and the sisters
view's "Aligned" geometry pick them up with no schema changes.

Usage:
    docker compose exec processing-server \
        python backfill_trajectory_alignment.py <dataset_id> [<dataset_id> ...]

Optional flags:
    --label-column   auto | hdbscan_cluster_topic | kmeans_cluster_topic
                     | cluster_topic | metadata:<column>   (default: auto)
                     metadata:<column> reads outcome labels from that
                     column of the dataset's metadata-table (e.g. a CSV
                     "success" column with true/false values).
    --success-value  outcome label marking reference trajectories
                     (default: "success"; case-insensitive, falls back
                     to substring match). The sentinel "all" switches to
                     UNSUPERVISED mode: the spine is built from every
                     trajectory, so deviation means "departs from the
                     median trajectory behavior at this stage" (an
                     anomaly lens). Outcome labels become optional —
                     datasets without any cluster labels get
                     traj_outcome="unlabeled".
    --spine-bins N   number of spine bins (default: 32)
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np
from dotenv import load_dotenv
from sqlalchemy import String, inspect, text

from shared.database import DatasetTable, get_database
from shared.database.database import (
    Dataset,
    Object,
    ReducedObject,
    create_metadata_table,
)
from shared.utils.logging import get_logger

load_dotenv()
logger = get_logger()

NEW_COLUMNS = ["traj_step", "traj_deviation", "traj_spine_pos", "traj_outcome"]
LABEL_COLUMN_CANDIDATES = [
    "hdbscan_cluster_topic",
    "kmeans_cluster_topic",
    "cluster_topic",
]
UNLABELED = "unlabeled"
# --success-value sentinel: reference = ALL trajectories (unsupervised).
ALL_REFERENCE = "all"


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _load_trajectories(
    session, dataset_id: int
) -> Tuple[Dict[str, List[int]], Dict[int, np.ndarray]]:
    """Group the dataset's objects into trajectories.

    Returns (trajectory key → member object ids in chunk order,
    object id → unit-normalized embedding). Chunk order is ascending
    object id — the same convention the client and QA doc-trace lines
    use. Sisterless objects become singleton trajectories.
    """
    members: Dict[str, List[int]] = defaultdict(list)
    embeddings: Dict[int, np.ndarray] = {}

    query = (
        session.query(Object.id, Object.sisters, Object.embedding)
        .filter(Object.dataset_id == dataset_id)
        .order_by(Object.id)
        .yield_per(500)
    )
    for oid, sisters, embedding in query:
        if not embedding:
            continue
        vec = np.asarray(embedding, dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm == 0.0 or not np.isfinite(norm):
            continue
        embeddings[oid] = vec / norm
        key = str(sisters) if sisters is not None else f"single_{oid}"
        members[key].append(oid)

    return members, embeddings


def _load_outcome_labels(
    session, dataset, label_column: str, required: bool = True
) -> Tuple[str, Dict[int, str]]:
    """object id → outcome label from the chosen ReducedObject column.

    label_column="auto" picks the first candidate column with any
    non-null coverage on the dataset's primary reducer;
    "metadata:<column>" reads from the dataset's metadata table instead.
    With required=False (unsupervised mode) missing reducers/labels
    return an empty mapping instead of aborting — every trajectory then
    gets traj_outcome=UNLABELED.
    """
    if label_column.startswith("metadata:"):
        return _load_metadata_labels(
            session, dataset, label_column.split(":", 1)[1], required
        )

    reducer = DatasetTable().get_primary_reducer(session, dataset)
    if reducer is None:
        if not required:
            logger.warning(
                f"Dataset {dataset.id} has no primary reducer; "
                f"traj_outcome will be '{UNLABELED}'."
            )
            return "", {}
        raise SystemExit(
            f"Dataset {dataset.id} has no primary reducer; process it first."
        )

    candidates = (
        LABEL_COLUMN_CANDIDATES if label_column == "auto" else [label_column]
    )
    for column in candidates:
        rows = (
            session.query(ReducedObject.object_id, getattr(ReducedObject, column))
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
                getattr(ReducedObject, column).isnot(None),
            )
            .all()
        )
        labels = {oid: str(val).strip() for oid, val in rows if str(val).strip()}
        if labels:
            return column, labels

    if not required:
        logger.warning(
            f"Dataset {dataset.id}: no outcome labels in {candidates}; "
            f"traj_outcome will be '{UNLABELED}'."
        )
        return "", {}
    raise SystemExit(
        f"Dataset {dataset.id}: no outcome labels found in any of {candidates}."
    )


def _load_metadata_labels(
    session, dataset, column: str, required: bool
) -> Tuple[str, Dict[int, str]]:
    """object id → outcome label from a metadata-table column."""
    table_name = f"metadata-table-{dataset.id}"
    fail_reason = None
    if table_name not in inspect(session.bind).get_table_names():
        fail_reason = f"dataset {dataset.id} has no metadata table"
    else:
        existing = {c["name"] for c in inspect(session.bind).get_columns(table_name)}
        if column not in existing:
            fail_reason = (
                f"metadata table has no column {column!r} "
                f"(available: {sorted(existing - {'object_id', 'dataset_id'})})"
            )
    if fail_reason is None:
        rows = session.execute(
            text(
                f'SELECT object_id, "{column}" FROM "{table_name}" '
                f'WHERE "{column}" IS NOT NULL AND dataset_id = :d'
            ),
            {"d": dataset.id},
        ).fetchall()
        labels = {oid: str(val).strip() for oid, val in rows if str(val).strip()}
        if labels:
            return f"metadata:{column}", labels
        fail_reason = f"metadata column {column!r} has no values"

    if not required:
        logger.warning(f"{fail_reason}; traj_outcome will be '{UNLABELED}'.")
        return "", {}
    raise SystemExit(f"Dataset {dataset.id}: {fail_reason}.")


def _trajectory_outcomes(
    members: Dict[str, List[int]], labels: Dict[int, str]
) -> Dict[str, str]:
    """Majority-vote outcome label per trajectory (UNLABELED if none)."""
    outcomes: Dict[str, str] = {}
    for key, oids in members.items():
        counts = Counter(labels[oid] for oid in oids if oid in labels)
        outcomes[key] = counts.most_common(1)[0][0] if counts else UNLABELED
    return outcomes


def _pick_reference_keys(
    outcomes: Dict[str, str], success_value: str
) -> List[str]:
    # "all" is reserved for unsupervised mode and handled by the caller
    # before this runs.
    wanted = success_value.strip().lower()
    exact = [k for k, o in outcomes.items() if o.lower() == wanted]
    if exact:
        return exact
    partial = [k for k, o in outcomes.items() if wanted in o.lower()]
    if partial:
        logger.warning(
            f"No outcome equals {success_value!r}; using substring matches."
        )
        return partial
    available = sorted(set(outcomes.values()))
    raise SystemExit(
        f"No trajectory has outcome {success_value!r}. "
        f"Available outcomes: {available}"
    )


# ---------------------------------------------------------------------------
# Spine + DTW
# ---------------------------------------------------------------------------

def _chunk_steps(n: int) -> np.ndarray:
    """Normalized within-trajectory positions for an n-chunk trajectory."""
    if n == 1:
        return np.array([0.5], dtype=np.float32)
    return np.arange(n, dtype=np.float32) / (n - 1)


def _build_spine(
    members: Dict[str, List[int]],
    embeddings: Dict[int, np.ndarray],
    reference_keys: List[str],
    bins: int,
) -> np.ndarray:
    """Per-step mean embedding of the reference trajectories (bins × dim)."""
    dim = next(iter(embeddings.values())).shape[0]
    sums = np.zeros((bins, dim), dtype=np.float64)
    counts = np.zeros(bins, dtype=np.int64)

    for key in reference_keys:
        oids = members[key]
        steps = _chunk_steps(len(oids))
        for oid, t in zip(oids, steps):
            k = min(bins - 1, int(t * bins))
            sums[k] += embeddings[oid]
            counts[k] += 1

    filled = np.flatnonzero(counts)
    if filled.size == 0:
        raise SystemExit("Reference trajectories contributed no embeddings.")

    spine = np.zeros_like(sums)
    spine[filled] = sums[filled] / counts[filled][:, None]
    # Linearly interpolate empty bins from their nearest filled neighbors
    # (endpoints clamp to the nearest filled bin).
    empty = np.flatnonzero(counts == 0)
    for k in empty:
        left = filled[filled < k]
        right = filled[filled > k]
        if left.size and right.size:
            lo, hi = left[-1], right[0]
            w = (k - lo) / (hi - lo)
            spine[k] = (1 - w) * spine[lo] + w * spine[hi]
        else:
            spine[k] = spine[left[-1] if left.size else right[0]]

    norms = np.linalg.norm(spine, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (spine / norms).astype(np.float32)


def _dtw_align(
    seq: np.ndarray, spine: np.ndarray
) -> Tuple[np.ndarray, np.ndarray]:
    """DTW-align a trajectory's chunk embeddings (n × dim) to the spine.

    Returns (deviation per chunk, normalized spine position per chunk).
    Deviation is the minimum cosine distance among the spine bins the
    chunk's DTW path matched; spine position is their mean bin, in [0,1].
    """
    n, bins = seq.shape[0], spine.shape[0]
    cost = 1.0 - seq @ spine.T  # n × bins cosine distances

    acc = np.full((n, bins), np.inf, dtype=np.float64)
    acc[0, 0] = cost[0, 0]
    for k in range(1, bins):
        acc[0, k] = acc[0, k - 1] + cost[0, k]
    for i in range(1, n):
        acc[i, 0] = acc[i - 1, 0] + cost[i, 0]
        row, prev = acc[i], acc[i - 1]
        for k in range(1, bins):
            row[k] = cost[i, k] + min(prev[k], row[k - 1], prev[k - 1])

    # Backtrack the optimal warping path, collecting matched bins per chunk.
    matched: List[List[int]] = [[] for _ in range(n)]
    i, k = n - 1, bins - 1
    matched[i].append(k)
    while i > 0 or k > 0:
        if i == 0:
            k -= 1
        elif k == 0:
            i -= 1
        else:
            step = int(
                np.argmin([acc[i - 1, k - 1], acc[i - 1, k], acc[i, k - 1]])
            )
            if step == 0:
                i, k = i - 1, k - 1
            elif step == 1:
                i -= 1
            else:
                k -= 1
        matched[i].append(k)

    deviation = np.empty(n, dtype=np.float32)
    spine_pos = np.empty(n, dtype=np.float32)
    denom = max(bins - 1, 1)
    for i in range(n):
        ks = matched[i]
        deviation[i] = min(cost[i, k] for k in ks)
        spine_pos[i] = float(np.mean(ks)) / denom
    return deviation, spine_pos


# ---------------------------------------------------------------------------
# Metadata-table writing
# ---------------------------------------------------------------------------

def _ensure_columns(session, dataset_id: int) -> None:
    """Create metadata-table-<id> if missing; add our columns if absent."""
    table_name = f"metadata-table-{dataset_id}"
    inspector = inspect(session.bind)
    if table_name not in inspector.get_table_names():
        create_metadata_table(dataset_id, {c: String for c in NEW_COLUMNS})
        return
    existing = {c["name"] for c in inspector.get_columns(table_name)}
    for column in NEW_COLUMNS:
        if column not in existing:
            session.execute(
                text(f'ALTER TABLE "{table_name}" ADD COLUMN "{column}" VARCHAR')
            )
    session.commit()


def _upsert_rows(session, dataset_id: int, rows: List[dict], batch: int = 500):
    """Insert or update per-object alignment values.

    (object_id, dataset_id) is the table's composite primary key, so a
    plain INSERT .. ON CONFLICT upsert covers both objects that already
    have a metadata row (CSV datasets) and those that don't.
    """
    table_name = f"metadata-table-{dataset_id}"
    column_list = ", ".join(f'"{c}"' for c in NEW_COLUMNS)
    value_list = ", ".join(f":{c}" for c in NEW_COLUMNS)
    assignments = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in NEW_COLUMNS)
    stmt = text(
        f'INSERT INTO "{table_name}" (object_id, dataset_id, {column_list}) '
        f"VALUES (:object_id, :dataset_id, {value_list}) "
        f"ON CONFLICT (object_id, dataset_id) DO UPDATE SET {assignments}"
    )
    for start in range(0, len(rows), batch):
        session.execute(stmt, rows[start : start + batch])
    session.commit()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def process_dataset(
    dataset_id: int, label_column: str, success_value: str, spine_bins: int
) -> None:
    with next(get_database()) as session:
        dataset = session.get(Dataset, dataset_id)
        if dataset is None:
            logger.error(f"Dataset {dataset_id} not found; skipping.")
            return

        logger.info(f"[{dataset_id}] loading objects + embeddings…")
        members, embeddings = _load_trajectories(session, dataset_id)
        if not members:
            logger.error(f"[{dataset_id}] no objects with embeddings; skipping.")
            return

        # success_value="all" → unsupervised: the spine is the median
        # behavior of EVERY trajectory (anomaly lens), and outcome labels
        # are best-effort instead of mandatory.
        unsupervised = success_value.strip().lower() == ALL_REFERENCE
        column, labels = _load_outcome_labels(
            session, dataset, label_column, required=not unsupervised
        )
        outcomes = _trajectory_outcomes(members, labels)
        if unsupervised:
            reference_keys = list(members.keys())
        else:
            reference_keys = _pick_reference_keys(outcomes, success_value)
        logger.info(
            f"[{dataset_id}] {len(members)} trajectories, "
            f"{len(embeddings)} chunks; outcome column={column or 'none'}; "
            f"{len(reference_keys)} reference "
            f"({'all — unsupervised' if unsupervised else '≈' + success_value}) "
            f"trajectories"
        )

        spine = _build_spine(members, embeddings, reference_keys, spine_bins)

        rows: List[dict] = []
        for key, oids in members.items():
            steps = _chunk_steps(len(oids))
            seq = np.stack([embeddings[oid] for oid in oids])
            deviation, spine_pos = _dtw_align(seq, spine)
            outcome = outcomes[key]
            for oid, t, dev, pos in zip(oids, steps, deviation, spine_pos):
                rows.append(
                    {
                        "object_id": oid,
                        "dataset_id": dataset_id,
                        "traj_step": f"{float(t):.6f}",
                        "traj_deviation": f"{float(dev):.6f}",
                        "traj_spine_pos": f"{float(pos):.6f}",
                        "traj_outcome": outcome,
                    }
                )

        _ensure_columns(session, dataset_id)
        _upsert_rows(session, dataset_id, rows)

        # Record the alignment config on the dataset so the client's
        # Aligned view can label its axes with the reference population.
        settings = dict(dataset.settings or {})
        settings["trajectory_alignment"] = {
            "success_value": success_value,
            "unsupervised": unsupervised,
            "label_column": column or None,
            "spine_bins": spine_bins,
            "trajectory_count": len(members),
            "chunk_count": len(rows),
        }
        dataset.settings = settings
        session.add(dataset)
        session.commit()

        devs = np.array([float(r["traj_deviation"]) for r in rows])
        logger.info(
            f"[{dataset_id}] wrote {len(rows)} rows "
            f"(deviation p50={np.percentile(devs, 50):.4f} "
            f"p95={np.percentile(devs, 95):.4f} max={devs.max():.4f})"
        )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_ids", nargs="+", type=int)
    def _label_column(value: str) -> str:
        if value == "auto" or value in LABEL_COLUMN_CANDIDATES:
            return value
        if value.startswith("metadata:") and value.split(":", 1)[1]:
            return value
        raise argparse.ArgumentTypeError(
            f"expected auto, {', '.join(LABEL_COLUMN_CANDIDATES)}, "
            f"or metadata:<column>; got {value!r}"
        )

    parser.add_argument(
        "--label-column",
        default="auto",
        type=_label_column,
        help=(
            "outcome label source: a ReducedObject cluster-topic column, "
            "or metadata:<column> for a metadata-table column"
        ),
    )
    parser.add_argument(
        "--success-value",
        default="success",
        help=(
            "outcome label marking reference trajectories; "
            "'all' = unsupervised (spine over every trajectory, labels optional)"
        ),
    )
    parser.add_argument("--spine-bins", type=int, default=32)
    args = parser.parse_args(argv)

    for dataset_id in args.dataset_ids:
        process_dataset(
            dataset_id, args.label_column, args.success_value, args.spine_bins
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

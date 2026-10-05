"""Typed per-dataset change feed (Phase 1 substrate).

``append_event`` allocates a per-dataset monotonic ``seq`` via an
upsert-increment on ``dataset_event_seq`` (race-free without table locks) and
inserts the event row in the same transaction. Consumers page with
``events_since(dataset_id, seq)`` — the basis for the /v2 events endpoint and
the WebSocket relay's fan-out.
"""

from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from shared.database.v2.models import DatasetEvent

_NEXT_SEQ_SQL = text(
    """
    INSERT INTO dataset_event_seq (dataset_id, n) VALUES (:dataset_id, 1)
    ON CONFLICT (dataset_id) DO UPDATE SET n = dataset_event_seq.n + 1
    RETURNING n
    """
)


def append_event(
    session: Session,
    dataset_id: int,
    event_type: str,
    payload: Optional[dict] = None,
    commit: bool = True,
) -> DatasetEvent:
    seq = session.execute(_NEXT_SEQ_SQL, {"dataset_id": dataset_id}).scalar_one()
    event = DatasetEvent(
        dataset_id=dataset_id, seq=seq, type=event_type, payload=payload
    )
    session.add(event)
    if commit:
        session.commit()
    return event


def events_since(
    session: Session, dataset_id: int, since_seq: int = 0, limit: int = 500
) -> list:
    return (
        session.query(DatasetEvent)
        .filter(DatasetEvent.dataset_id == dataset_id, DatasetEvent.seq > since_seq)
        .order_by(DatasetEvent.seq)
        .limit(limit)
        .all()
    )


def latest_events(session: Session, dataset_id: int, limit: int = 5) -> list:
    """The most recent ``limit`` events, in ascending seq order (the tail of
    the feed — ``events_since`` only pages forward from a floor)."""
    rows = (
        session.query(DatasetEvent)
        .filter(DatasetEvent.dataset_id == dataset_id)
        .order_by(DatasetEvent.seq.desc())
        .limit(limit)
        .all()
    )
    return list(reversed(rows))

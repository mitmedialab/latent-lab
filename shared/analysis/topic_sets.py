"""Topic-set lifecycle shared by the producers (ADR-072).

A producer builds a NEW set in state ``building`` and flips it to ``ready``
at the end; when the build raises half-way the set used to stay
``building`` forever (bottom-up commits as it goes) or vanish with the
rollback (top-down), and nothing recorded why. ``abandon_topic_set`` is
the one failure path: roll the open transaction back, drop whatever nodes
the set already committed (members cascade), and park the set as
``failed`` with the error in ``params`` — never ``ready``, so serving
(which reads only ``ready`` sets) ignores it, and the next successful
build is still generation ``prior.generation + 1`` off the last READY set.
"""

import logging

from sqlalchemy.orm import Session

from shared.database.v2.models import TopicNode, TopicSet

logger = logging.getLogger(__name__)

ERROR_CHARS = 1000


def abandon_topic_set(session: Session, topic_set_id: int, exc: BaseException) -> None:
    """Best-effort: a failure here must never mask the build's own error
    (the caller re-raises that one)."""
    try:
        session.rollback()
        topic_set = session.get(TopicSet, topic_set_id)
        if topic_set is None:
            return  # never committed — nothing to clean up
        dropped = (
            session.query(TopicNode)
            .filter(TopicNode.topic_set_id == topic_set_id)
            .delete(synchronize_session=False)
        )
        topic_set.state = "failed"
        topic_set.params = {
            **(topic_set.params or {}),
            "error": f"{type(exc).__name__}: {exc}"[:ERROR_CHARS],
        }
        session.commit()
        logger.warning(
            f"dataset {topic_set.dataset_id}: {topic_set.producer} topic set "
            f"{topic_set_id} abandoned after {dropped} node(s): {exc}"
        )
    except Exception as cleanup_exc:  # pragma: no cover — diagnostics only
        logger.error(
            f"topic set {topic_set_id}: could not record the failed build: {cleanup_exc}"
        )
        try:
            session.rollback()
        except Exception:
            pass

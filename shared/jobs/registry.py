"""Step registry: maps job kinds to handler callables.

A handler takes (session, payload) and returns a JSON-serializable result
dict (or None). Raising marks the job failed-with-retry. Handlers must be
idempotent — the queue guarantees at-least-once execution.
"""

import logging
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)

Handler = Callable[..., Optional[dict]]

_REGISTRY: Dict[str, Handler] = {}


def step(kind: str):
    """Decorator: ``@step("parse")`` registers a handler for that job kind."""

    def register(fn: Handler) -> Handler:
        if kind in _REGISTRY and _REGISTRY[kind] is not fn:
            logger.warning(f"job step '{kind}' re-registered; replacing handler")
        _REGISTRY[kind] = fn
        return fn

    return register


def get_handler(kind: str) -> Optional[Handler]:
    return _REGISTRY.get(kind)


def registered_kinds() -> list:
    return sorted(_REGISTRY)


@step("noop")
def _noop(session, payload):
    """Smoke-test step: proves claim → execute → complete across workers."""
    return {"echo": payload}

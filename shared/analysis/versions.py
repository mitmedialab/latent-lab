"""Version stamps for the v2 analysis plane (ADR-072 follow-up).

Every topic set and every item layout records WHICH producer built it, so
an audit of an existing dataset never has to infer fidelity from the shape
of ``params`` (the placeholder top-down producer stamped
``{"method": "kmeans_mid_dim", …}``; the parity producer stamps ``method``
in {"hdbscan", "kmeans"} plus ``levels`` / ``nodes`` / ``clusters``; the
bottom-up producer stamped nothing at all). The stamps are the one
contract ``shared/analysis/audit.py`` classifies on:

- a topic set whose ``params`` carry no ``producer_version`` was built
  before the stamps (implicitly version 1, the placeholder era);
- a layout whose ``params`` carry no ``layout_version`` was fitted before
  the stamps (implicitly version 1: PCA by default, no Procrustes-aligned
  refits).

Bump a constant when the producer's OUTPUT changes in a way an existing
dataset should be rebuilt for — not for internal refactors. The audit
reports every set / layout stamped below the current constant as stale.
"""

from typing import Optional

#: The parity top-down producer (HDBSCAN hierarchy, nearest-centroid
#: samples, body leads, boilerplate-stripped titles, re-prompt before any
#: suffix) and the bottom-up producer as of the same release. The
#: placeholder producer is implicitly 1.
TOPIC_PRODUCER_VERSION = 2

#: Layouts fitted through ``resolve_projection_method`` (UMAP where
#: umap-learn is installed, PCA when pinned) with Procrustes-aligned refits.
#: Pre-stamp PCA layouts are implicitly 1.
LAYOUT_VERSION = 2

#: What an unstamped row counts as.
IMPLICIT_VERSION = 1

TOPIC_STAMP_KEY = "producer_version"
LAYOUT_STAMP_KEY = "layout_version"


def stamp_topic_params(params: Optional[dict]) -> dict:
    """``params`` for a NEW topic set: the producer's own record plus the
    current ``producer_version``."""
    return {**(params or {}), TOPIC_STAMP_KEY: TOPIC_PRODUCER_VERSION}


def stamp_layout_params(params: Optional[dict]) -> dict:
    """``params`` for a NEW item layout: the fit's own record plus the
    current ``layout_version``."""
    return {**(params or {}), LAYOUT_STAMP_KEY: LAYOUT_VERSION}


def topic_producer_version(params: Optional[dict]) -> int:
    """The version a topic set was built with (``IMPLICIT_VERSION`` when
    unstamped or unreadable)."""
    return _read(params, TOPIC_STAMP_KEY)


def layout_version(params: Optional[dict]) -> int:
    """The version a layout was fitted with (``IMPLICIT_VERSION`` when
    unstamped or unreadable)."""
    return _read(params, LAYOUT_STAMP_KEY)


def _read(params: Optional[dict], key: str) -> int:
    value = (params or {}).get(key) if isinstance(params, dict) else None
    try:
        return int(value) if value is not None else IMPLICIT_VERSION
    except (TypeError, ValueError):
        return IMPLICIT_VERSION

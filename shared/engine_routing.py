"""Which processing engine a NEW dataset is created on (ADR-078).

Two engines coexist: the legacy 12-step pipeline and the v2 ingest /
serving / analysis engine (ADR-068..072). A dataset runs on v2 when its
``settings.engine == "v2"``; the flag is stamped once, at creation, by the
door that creates the row. Until ADR-078 the only way a door stamped it
was an explicit per-request ``settings.engine`` (which the client never
sends), so every hosted deployment's v2 engine sat idle while its job
workers ran.

This module is the ONE place that decides the engine for a new dataset:

    request ``settings.engine``  >  user / tenant AI Settings ``engine``
      >  deployment default (homescreen AI Settings ``default_engine``
                             → ``LATENTLAB_DEFAULT_ENGINE`` env → legacy)

…subject to the door's parity level in ``DOOR_V2_SUPPORT``: the
deployment default moves a door to v2 only when that door ingests on v2
everything it ingests on legacy; a door whose v2 lane would silently drop
content (live URL sources: binaries, frontmatter dates, author chunks)
goes to v2 only on an explicit ask; a door with no v2 lane at all
(folder uploads, local live folders, the Algorithmic Mirror merge) stays
on legacy and refuses an explicit ask with an actionable error instead of
creating a row no engine will ever advance.

Import-safe: nothing here touches the database at import time. The
deployment tier is read lazily through ``shared.ai_client.settings``;
callers (and tests) may pass ``system=`` to bypass that read.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Mapping, Optional

from shared.app_registry import (
    UPLOAD_FOLDER,
    UPLOAD_GENERATE,
    UPLOAD_LIVE_FOLDER,
    UPLOAD_LIVE_URL,
    UPLOAD_MIRROR,
    UPLOAD_SHEET,
    UPLOAD_TENANT_PUSH,
)

logger = logging.getLogger(__name__)

ENGINE_LEGACY = "legacy"
ENGINE_V2 = "v2"
ENGINES = (ENGINE_LEGACY, ENGINE_V2)

#: Environment variable holding the deployment-wide default engine.
DEFAULT_ENGINE_ENV = "LATENTLAB_DEFAULT_ENGINE"
#: ``system_settings`` key (homescreen AI Settings, admin tier) that
#: overrides the environment variable.
DEFAULT_ENGINE_SETTING = "default_engine"
#: What applies when neither tier says anything. v2 since the ADR-078
#: parity phases closed the viewer gaps (A–O); ``LATENTLAB_DEFAULT_ENGINE=
#: legacy`` or the admin AI Settings keep the 12-step pipeline for new
#: datasets. Existing datasets are untouched: the engine is decided once,
#: at creation, and stored on the row.
BUILTIN_DEFAULT_ENGINE = ENGINE_V2

# ── Door parity levels ───────────────────────────────────────────────
#: The deployment default routes this door to v2: its v2 lane ingests
#: everything its legacy lane ingests.
V2_DEFAULT = "default"
#: v2 only on an explicit ask (request, or a user / tenant AI Settings
#: pin). The deployment default never moves it — the v2 lane would
#: silently drop content legacy keeps.
V2_EXPLICIT = "explicit"
#: No v2 lane. An explicit ask is refused (``EngineUnavailable``), never
#: stamped onto a row the legacy poller would skip forever.
V2_NONE = "none"

#: door → (level, why the default leaves it on legacy — None at V2_DEFAULT).
#: The parity audit behind each row is ADR-078's matrix; flip a row here
#: (and only here) when its gap closes.
DOOR_V2_SUPPORT: dict = {
    UPLOAD_SHEET: (V2_DEFAULT, None),
    UPLOAD_TENANT_PUSH: (V2_DEFAULT, None),
    UPLOAD_GENERATE: (V2_DEFAULT, None),
    UPLOAD_LIVE_URL: (
        V2_EXPLICIT,
        "the v2 live sync skips images unless the embedding space has an "
        "image lane, reads scanned PDFs and legacy Office files only where "
        "the parser service runs, and has no author-level chunking lane",
    ),
    UPLOAD_FOLDER: (
        V2_NONE,
        "folder uploads have no v2 lane (the binary/parser lane has not "
        "landed); files are parsed by the legacy processing server",
    ),
    UPLOAD_LIVE_FOLDER: (
        V2_NONE,
        "local live folders are watched by the legacy processing server; "
        "use a live URL dataset with source_type='folder' for the v2 lane",
    ),
    UPLOAD_MIRROR: (
        V2_NONE,
        "the Algorithmic Mirror enrichment and harmonisation stages run "
        "only inside the legacy processing server",
    ),
}


#: Live source types whose v2 lane differs from the live-URL door's row
#: above: source_type → (level, reason). ``POST /create-live-url-dataset``
#: serves several adapters, and the local ``folder`` source is the one the
#: filescape desktop app creates every landscape through (it asks for v2
#: explicitly). Its row is the place to flip when the remaining gap — a
#: joint lane for the local text + vision pair — closes.
LIVE_SOURCE_V2_SUPPORT: dict = {
    "folder": (
        V2_EXPLICIT,
        "the v2 folder sync skips images unless the embedding space has an "
        "image lane (the local text + vision pair is not one yet) and reads "
        "scanned PDFs and legacy Office files only where the parser service "
        "runs",
    ),
}


class EngineUnavailable(ValueError):
    """An explicit ask for an engine this door cannot create a dataset on.
    Doors turn it into a 422; the message is written for the person who
    sent the request."""

    def __init__(self, door: str, engine: str, reason: str):
        self.door = door
        self.engine = engine
        self.reason = reason
        super().__init__(
            f"This upload method cannot create a dataset on the {engine!r} "
            f"engine: {reason}. Omit settings.engine (or send 'legacy')."
        )


@dataclass(frozen=True)
class EngineDecision:
    """The engine a door creates its dataset on, and why."""

    engine: str
    door: str
    #: Which tier decided: 'request', 'settings' (user / tenant AI
    #: Settings), 'deployment' (default_engine / env), 'builtin', or
    #: 'door' (the deployment default wanted v2 but the door is not at
    #: parity — see ``note``).
    source: str
    #: Set when the default wanted v2 and the door stayed on legacy:
    #: the parity reason, for the door's log line.
    note: Optional[str] = None

    @property
    def is_v2(self) -> bool:
        return self.engine == ENGINE_V2


def normalize_engine(value) -> Optional[str]:
    """``'legacy'`` / ``'v2'`` (case- and whitespace-insensitive) or None
    for anything else, including the empty string."""
    if value is None:
        return None
    text = str(value).strip().lower()
    return text if text in ENGINES else None


def _default_engine_with_source(system: Optional[Mapping] = None) -> tuple:
    """``(engine, tier)`` — tier is 'deployment' when a stored setting or the
    environment variable decided, 'builtin' otherwise."""
    if system is None:
        from shared.ai_client.settings import get_system_settings

        system = get_system_settings() or {}
    stored = system.get(DEFAULT_ENGINE_SETTING)
    if stored not in (None, ""):
        engine = normalize_engine(stored)
        if engine:
            return engine, "deployment"
        logger.warning(
            f"system_settings.{DEFAULT_ENGINE_SETTING}={stored!r} is not one of "
            f"{ENGINES}; ignoring it"
        )
    env = os.getenv(DEFAULT_ENGINE_ENV, "")
    if env.strip():
        engine = normalize_engine(env)
        if engine:
            return engine, "deployment"
        logger.warning(
            f"{DEFAULT_ENGINE_ENV}={env!r} is not one of {ENGINES}; ignoring it"
        )
    return BUILTIN_DEFAULT_ENGINE, "builtin"


def get_default_engine(system: Optional[Mapping] = None) -> str:
    """The deployment-wide default engine for new datasets.

    Precedence (same shape as every other deployment knob in
    ``shared/ai_client/settings.py``): homescreen AI Settings
    ``default_engine`` → ``LATENTLAB_DEFAULT_ENGINE`` → ``legacy``. An
    unrecognised value at either tier is logged and skipped, never
    treated as v2.

    ``system`` lets a caller resolve over an explicit system-settings
    dict (a PATCH validating what it is about to store, or a test) instead
    of the live row.
    """
    return _default_engine_with_source(system)[0]


def door_v2_support(door: str, source_type: Optional[str] = None) -> tuple:
    """``(level, reason)`` for a door; an unregistered door counts as
    having no v2 lane (fail closed). On the live-URL door a ``source_type``
    with its own row in ``LIVE_SOURCE_V2_SUPPORT`` answers with that row."""
    if door == UPLOAD_LIVE_URL and source_type:
        row = LIVE_SOURCE_V2_SUPPORT.get(str(source_type).strip().lower())
        if row is not None:
            return row
    return DOOR_V2_SUPPORT.get(door, (V2_NONE, "no v2 lane is registered for this upload method"))


def decide_engine(
    door: str,
    *,
    request_overrides: Optional[Mapping] = None,
    settings_seed: Optional[Mapping] = None,
    system: Optional[Mapping] = None,
    source_type: Optional[str] = None,
) -> EngineDecision:
    """Decide the engine for a dataset about to be created through ``door``.

    ``source_type`` (live-URL door only) selects that adapter's own parity
    row when it has one (``LIVE_SOURCE_V2_SUPPORT``).

    ``request_overrides`` is the per-call ``settings`` body (None when the
    request carried none); ``settings_seed`` is the merged seed
    ``build_dataset_settings_seed`` produced (tenant → user → request), so
    an ``engine`` in it that the request did not send came from a user or
    tenant AI Settings pin.

    Raises ``EngineUnavailable`` for an explicit *request* ask that the
    door cannot honour: ``v2`` on a door with no v2 lane, or ``v2`` on a
    live URL dataset that also asks for author-level chunking (no v2
    author lane — the same refusal ``make migrate-v2`` makes). A user /
    tenant pin is not a request: on such a door it is logged and the
    dataset goes to legacy, so a stale AI Settings value can never
    produce a row that nothing advances.
    """
    level, reason = door_v2_support(door, source_type)
    request_overrides = request_overrides or {}
    settings_seed = settings_seed or {}

    requested = normalize_engine(request_overrides.get("engine"))
    pinned = normalize_engine(settings_seed.get("engine")) if "engine" not in request_overrides else None

    def _refuse_if_unavailable(engine: str, origin: str) -> Optional[EngineDecision]:
        if engine != ENGINE_V2:
            return None
        if level == V2_NONE:
            if origin == "request":
                raise EngineUnavailable(door, engine, reason)
            logger.warning(
                f"engine_routing[{door}]: AI Settings pin engine=v2 ignored — {reason}"
            )
            return EngineDecision(ENGINE_LEGACY, door, "door", reason)
        if door == UPLOAD_LIVE_URL and settings_seed.get("code_chunking_method") == "author":
            author_reason = (
                "author-level chunking (code_chunking_method='author') has no "
                "v2 lane yet; its items are git-blame regions the v2 sync "
                "cannot reproduce"
            )
            if origin == "request":
                raise EngineUnavailable(door, engine, author_reason)
            logger.warning(
                f"engine_routing[{door}]: AI Settings pin engine=v2 ignored — {author_reason}"
            )
            return EngineDecision(ENGINE_LEGACY, door, "door", author_reason)
        return None

    if requested:
        return _refuse_if_unavailable(requested, "request") or EngineDecision(
            requested, door, "request"
        )
    if pinned:
        return _refuse_if_unavailable(pinned, "settings") or EngineDecision(
            pinned, door, "settings"
        )

    default, source = _default_engine_with_source(system)
    if default == ENGINE_V2 and level != V2_DEFAULT:
        return EngineDecision(ENGINE_LEGACY, door, "door", reason)
    return EngineDecision(default, door, source)


def apply_engine_decision(settings_seed: Optional[dict], decision: EngineDecision) -> Optional[dict]:
    """Make ``dataset.settings`` tell the truth about the decision.

    v2 → the seed carries ``engine="v2"`` (every engine check in the tree
    reads exactly that key). Legacy → an ``engine`` key already in the
    seed (a stale user-tier ``v2`` on a door that cannot route, or an
    explicit ``legacy``) is rewritten to ``"legacy"``; a seed without the
    key is left untouched, and a ``None`` seed stays ``None`` — so with
    the knob unset nothing about a legacy dataset's settings changes.
    """
    if decision.is_v2:
        seed = dict(settings_seed or {})
        seed["engine"] = ENGINE_V2
        return seed
    if settings_seed and "engine" in settings_seed:
        seed = dict(settings_seed)
        seed["engine"] = ENGINE_LEGACY
        return seed
    return settings_seed


def describe_decision(decision: EngineDecision) -> str:
    """One log line per created dataset, so a deployment's routing is
    diagnosable from the app-server log alone."""
    if decision.note:
        return (
            f"engine={decision.engine} (door {decision.door!r} stays on legacy "
            f"although the deployment default is v2: {decision.note})"
        )
    return f"engine={decision.engine} (decided by the {decision.source} tier)"

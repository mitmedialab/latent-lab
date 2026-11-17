"""Embedding-space lifecycle (Phase 2).

The space is resolved ONCE, at dataset creation, from the layered settings
resolver and frozen on the row — every later embed call uses the space's
provider+model, never the deployment globals. This is what makes ADR-056's
per-dataset model selection real (the legacy pipeline wrote it into settings
and then resolved globally anyway).

The provider and model are decided as a PAIR by
``shared.ai_client.settings.resolve_embedding_space`` — the one resolver
every door and both engines share — never key by key: a tier that pins
only ``embedding_provider`` must not be paired with another tier's model
(that is how a user's ``cohere`` met the deployment's
``text-embedding-3-small`` and every embed job failed). An incompatible
or missing pair raises ``EmbeddingConfigError`` here, BEFORE a row is
frozen; the doors call the resolver even earlier, before the dataset row
exists, so the person sees a 422 instead of a failed build.

``dims=0`` is the not-yet-frozen sentinel: most providers don't declare
dimensions ahead of time, so the first embed batch freezes dims + signature
(steps._check_signature); every subsequent write must match or is rejected
with SpaceSignatureError — the ADR-053 409 generalized to all sources.
A space still at ``dims=0`` has embedded nothing, so a re-run that passes
``heal_unfrozen=True`` may re-declare its provider/model from the current
settings — the recovery path for a dataset created under a bad pair.
"""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from shared.database.v2.models import EmbeddingSpace

logger = logging.getLogger(__name__)


def resolve_space_pair(dataset_id: int, dataset_settings: Optional[dict]):
    """(provider, model) for ``dataset_id`` from its stored settings + the
    deployment tier — the shared resolver, with the origin named for the
    error message and the per-dataset recovery path appended: a stored
    pair is fixed on the dataset (PATCH /dataset/{id}/settings), not in
    the AI Settings that only new datasets read."""
    from shared.ai_client.settings import EmbeddingConfigError, resolve_embedding_space

    try:
        return resolve_embedding_space(
            dataset_settings or {}, origin=f"dataset {dataset_id}'s settings"
        )
    except EmbeddingConfigError as exc:
        raise EmbeddingConfigError(
            f"{exc} For this existing dataset, set embedding_provider and "
            f"embedding_model together via PATCH /dataset/{dataset_id}/settings "
            "(or null both to take the deployment default), then run it again."
        ) from exc


def stamp_embedding_pair(settings: dict, *, origin: str = "the upload settings") -> tuple:
    """Decide a NEW dataset's (provider, model) from its settings seed and
    write the pair back into the seed, so the dataset records what it will
    be frozen with — the same way the legacy snapshot records
    ``embedding_model`` — and every later resolution over its stored
    settings is deterministic. Called by every door BEFORE the dataset row
    exists: EmbeddingConfigError here becomes a 422 the person can act on
    instead of a build that dies in the embed job. Returns the pair."""
    from shared.ai_client.settings import resolve_embedding_space

    provider, model = resolve_embedding_space(settings, origin=origin)
    settings["embedding_provider"] = provider
    settings["embedding_model"] = model
    return provider, model


def _heal_unfrozen_space(
    session: Session, dataset_id: int, dataset_settings: Optional[dict], space: EmbeddingSpace
) -> None:
    """Re-declare a never-embedded space from the current settings when
    they resolve to a different pair.

    When they resolve to NO pair at all, what happens depends on WHOSE
    settings failed: a dataset whose own stored settings pin something
    incoherent must not embed under a declaration that contradicts its
    record, so the resolver's actionable error (naming
    PATCH /dataset/{id}/settings) propagates — that is the recovery path
    this function exists for. A dataset that pins nothing and merely
    finds the DEPLOYMENT tier broken keeps its declared pair when that
    pair is itself coherent: the decision taken at creation is still a
    valid one, and a deployment whose tier broke after the fact must not
    take a healthy dataset down with it."""
    from shared.ai_client.settings import (
        EmbeddingConfigError,
        _clean_model,
        _clean_provider,
        embedding_pair_problem,
    )

    try:
        provider, model = resolve_space_pair(dataset_id, dataset_settings)
    except EmbeddingConfigError as exc:
        stored = dataset_settings or {}
        pins_own_pair = bool(
            _clean_provider(stored.get("embedding_provider"))
            or _clean_model(stored.get("embedding_model"))
        )
        declared_ok = (
            bool(space.provider)
            and bool(space.model)
            and embedding_pair_problem(space.provider, space.model) is None
        )
        if pins_own_pair or not declared_ok:
            raise
        logger.warning(
            f"dataset {dataset_id}: the deployment settings no longer resolve to "
            f"an embedding pair ({exc}); keeping the declared "
            f"{space.provider}/{space.model}"
        )
        return
    if (provider, model) != (space.provider, space.model):
        logger.warning(
            f"dataset {dataset_id}: primary embedding space was declared "
            f"as {space.provider}/{space.model} but nothing was embedded; "
            f"re-declaring it as {provider}/{model} from the current settings"
        )
        space.provider = provider
        space.model = model
        space.signature = None
        space.task_type = _text_task_for(model)
        space.modality_coverage = _coverage_for(space, dataset_settings)
        session.commit()
        return
    # Same pair, still nothing embedded: the text task may be declared now
    # (the door that created the row can run without the vision backend's
    # environment; the worker that embeds has it).
    task = _text_task_for(space.model)
    if task != (space.task_type or None):
        space.task_type = task
        space.modality_coverage = _coverage_for(space, dataset_settings)
        session.commit()


def _text_task_for(model: Optional[str]) -> Optional[str]:
    """The text task a never-embedded space of ``model`` is declared with
    (the paired-lane marker for a Nomic text model where the paired vision
    backend runs — ``shared.ingest.media.paired_text_task_for``). Decided
    only while nothing is embedded: afterwards the vectors are the truth."""
    from shared.ingest.media import paired_text_task_for

    try:
        return paired_text_task_for(model)
    except Exception as exc:  # noqa: BLE001 — never block a declaration
        logger.debug(f"text task probe failed for {model!r}: {exc}")
        return None


def _coverage_for(space: EmbeddingSpace, dataset_settings: Optional[dict]) -> list:
    """``modality_coverage`` for a declared space: ``["text", "image"]``
    when the media lane (ADR-080) can embed images into it, else
    ``["text"]``. A probe that fails leaves the space text-only; the embed
    step extends the list the first time an image vector lands."""
    from shared.ingest.media import modality_coverage_for

    try:
        return modality_coverage_for(space, dataset_settings)
    except Exception as exc:  # noqa: BLE001 — never block a declaration
        logger.debug(f"dataset {space.dataset_id}: media capability probe failed ({exc})")
        return ["text"]


def ensure_primary_space(
    session: Session,
    dataset_id: int,
    dataset_settings: Optional[dict] = None,
    *,
    heal_unfrozen: bool = False,
) -> EmbeddingSpace:
    """Return the dataset's primary space, creating and freezing it from the
    settings resolver on first call.

    Resolution precedence for the provider/model PAIR mirrors the pipeline
    snapshot: explicit dataset settings (embedding_provider /
    embedding_model) → role resolver (system settings → env → autodetect),
    validated for compatibility (see ``resolve_embedding_space``).

    ``heal_unfrozen``: when the existing space has embedded nothing yet
    (``dims == 0``) and the settings now resolve to a different pair,
    re-declare the space instead of returning the stale one — a dataset
    whose first run failed on a bad pair recovers on its next run once the
    settings are fixed. Never touches a frozen space: its vectors ARE the
    truth about provider/model.
    """
    space = (
        session.query(EmbeddingSpace)
        .filter(
            EmbeddingSpace.dataset_id == dataset_id,
            EmbeddingSpace.is_primary.is_(True),
        )
        .first()
    )
    if space is not None:
        if heal_unfrozen and not space.dims:
            _heal_unfrozen_space(session, dataset_id, dataset_settings, space)
        return space

    provider, model = resolve_space_pair(dataset_id, dataset_settings)

    space = EmbeddingSpace(
        dataset_id=dataset_id,
        name="primary",
        provider=provider,
        model=model,
        dims=0,  # frozen by the first embed batch
        normalization="none",
        modality_coverage=["text"],
        is_primary=True,
        signature_provenance="declared",
        # Paired-lane marker (ADR-081): a Nomic text space declared where
        # the Nomic vision backend runs embeds every text with the
        # alignment prefix, so images can join the same space.
        task_type=_text_task_for(model),
    )
    # What the media lane can do for this pair is decided once, here, and
    # recorded on the row (ADR-080 §A); the embed step re-reads the lane
    # per item but never has to guess what the space was declared for.
    space.modality_coverage = _coverage_for(space, dataset_settings)
    session.add(space)
    session.commit()
    logger.info(
        f"dataset {dataset_id}: primary embedding space frozen to "
        f"{provider}/{model} (modalities: {', '.join(space.modality_coverage)}"
        f"{', text task: ' + space.task_type if space.task_type else ''})"
    )
    return space

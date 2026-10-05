"""Auto-seed concept projections at dataset upload time.

This is the one-shot LLM call that proposes N orthogonal latent axes a
curious user might want to explore beyond the dataset's primary topic axis.

The actual projection job (AlignedUMAP, Procrustes, clustering, labeling) is
NOT run here — this module only:

  1. Samples ~80 items across existing clusters
  2. Asks the LLM to propose N axis names + descriptions
  3. Inserts concept_projection rows with status="pending"

The processing-server main loop's pending-concept poller picks them up and
runs them through the regular concept_projection_job pipeline. This keeps
auto-seed non-blocking from the user's perspective: the dataset becomes
viewable as soon as base processing finishes; concepts trickle in over the
next minute or two.
"""

from __future__ import annotations

import json
import random
import re
from typing import List, Optional

from shared.ai_client import get_chat_completion_response, get_chat_model, get_embedding_model
from shared.database import (
    ConceptProjection,
    ConceptProjectionTable,
    Dataset,
    DatasetTable,
    Object,
    Topic,
    get_database,
)
from shared.utils.logging import get_logger

logger = get_logger()


# Hard cap from spec §"Configuration Defaults Summary".
MAX_AUTO_SEEDED = 5
SAMPLE_ITEMS = 80
SAMPLE_ITEM_TEXT_CHARS = 280


PROPOSAL_PROMPT_TEMPLATE = """A user uploaded a dataset. Below are item samples and the discovered topics.
Topics describe the primary "what" axis of the data.

Propose {n} additional latent axes — orthogonal re-slicings a curious user might want
to explore. Examples of such axes:
  - methodology vs. substance
  - tone or register
  - temporal framing
  - abstraction level
  - audience
  - normative vs. descriptive

For each axis, return JSON:
{{
  "name": "<2-4 words>",
  "description": "<one sentence, what varying this axis would reveal>"
}}

Samples:
{samples}

Existing topics:
{topics}

Return a JSON array of exactly {n} objects. No prose, no markdown — just the JSON.
"""


def _sample_items(dataset_id: int, n: int = SAMPLE_ITEMS) -> List[str]:
    with next(get_database()) as session:
        rows = (
            session.query(Object.title, Object.text)
            .filter(Object.dataset_id == dataset_id)
            .all()
        )
    if not rows:
        return []

    if len(rows) > n:
        rng = random.Random(42)
        rows = rng.sample(list(rows), n)

    out = []
    for title, text in rows:
        title = (title or "").strip()
        text = (text or "")
        if isinstance(text, list):
            text = " ".join(str(t) for t in text)
        text = str(text).strip()
        if len(text) > SAMPLE_ITEM_TEXT_CHARS:
            text = text[:SAMPLE_ITEM_TEXT_CHARS] + "…"
        snippet = title if not text else (f"{title}: {text}" if title else text)
        if snippet:
            out.append(snippet)
    return out


def _existing_topics(dataset_id: int) -> List[str]:
    with next(get_database()) as session:
        rows = (
            session.query(Topic.text)
            .filter(Topic.dataset_id == dataset_id)
            .all()
        )
    return [r[0] for r in rows if r and r[0]]


def _parse_proposals(raw: str, n: int) -> List[dict]:
    """Extract a JSON array of {name, description} objects from a chat response.

    Tolerant of markdown fences and stray prose around the JSON block.
    """
    if not raw:
        return []
    raw = raw.strip()
    # Strip ```json ... ``` fences
    raw = re.sub(r"^```(?:json)?", "", raw, flags=re.IGNORECASE).strip()
    raw = re.sub(r"```$", "", raw).strip()

    # Find the first JSON array; fall back to the entire string.
    match = re.search(r"\[\s*{.*?}\s*\]", raw, flags=re.DOTALL)
    blob = match.group(0) if match else raw

    try:
        parsed = json.loads(blob)
    except json.JSONDecodeError as e:
        logger.warning(f"concept seeding: could not parse LLM JSON ({e}); raw was: {raw[:300]}")
        return []

    if not isinstance(parsed, list):
        return []

    out = []
    for entry in parsed[: max(1, n)]:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        desc = str(entry.get("description") or "").strip()
        if name and desc:
            out.append({"name": name, "description": desc})
    return out


def auto_seed_concepts_for_dataset(dataset_id: int) -> int:
    """Run one LLM proposal call, insert N pending concept_projection rows.

    Reads `concept_seeding_count` from `dataset.settings` (already snapshotted
    by the dataset_processor) — falls back to 3 if absent. Returns the number
    of concept rows actually created.
    """
    with next(get_database()) as session:
        dataset: Dataset = DatasetTable().get_record_by_id(session, dataset_id)
    if not dataset:
        return 0

    settings = dict(dataset.settings or {})
    n = int(settings.get("concept_seeding_count", 3))
    n = max(1, min(MAX_AUTO_SEEDED, n))

    samples = _sample_items(dataset_id)
    topics = _existing_topics(dataset_id)
    if not samples:
        logger.info(f"concept seeding: dataset {dataset_id} has no samples; skipping")
        return 0

    prompt = PROPOSAL_PROMPT_TEMPLATE.format(
        n=n,
        samples="\n---\n".join(samples),
        topics=", ".join(topics) if topics else "(none extracted)",
    )

    try:
        resp = get_chat_completion_response(
            model=get_chat_model(),
            messages=[
                {"role": "system",
                 "content": "You generate latent axes for exploring a dataset. Return strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.4,
        )
    except Exception as e:
        logger.error(f"concept seeding LLM call failed for dataset {dataset_id}: {e}")
        return 0

    proposals = _parse_proposals(resp, n)
    if not proposals:
        logger.warning(f"concept seeding: no usable proposals for dataset {dataset_id}")
        return 0

    embedding_model = (settings.get("embedding_model") or get_embedding_model() or "").strip()

    table = ConceptProjectionTable()
    created = 0
    with next(get_database()) as session:
        for entry in proposals:
            # Skip duplicates by name on the same dataset
            if table.get_by_dataset_and_name(session, dataset_id, entry["name"]):
                continue
            row = ConceptProjection(
                dataset_id=dataset_id,
                name=entry["name"][:255],
                description=entry["description"],
                direction_vector=[],
                exemplar_spec={
                    "mode": "real_item_centroid",
                    "description": entry["description"],
                },
                procrustes_transform=None,
                source="auto_seeded",
                status="pending",
                error_message=None,
                embedding_model=embedding_model,
            )
            session.add(row)
            created += 1
        if created:
            session.commit()

    logger.info(f"concept seeding: created {created} pending concept(s) for dataset {dataset_id}")
    return created

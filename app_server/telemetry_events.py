"""Telemetry event ingest — append-only JSONL telemetry for ?kiosk= sessions.

Unauthenticated by design: visitors follow a public link carrying an id
query param; the dataset itself is what gates who can interact with the
system.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator

from rate_limit import rate_limited
from shared.utils.logging import get_logger

logger = get_logger()
router = APIRouter()

TELEMETRY_EVENTS_PATH = Path(
    os.environ.get("TELEMETRY_EVENTS_PATH", "/var/lib/latentlab/telemetry-events")
)
VISITOR_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
MAX_EVENTS_PER_BATCH = 200
MAX_EVENT_NAME_LEN = 64
MAX_PAYLOAD_JSON_BYTES = 4096


class TelemetryEvent(BaseModel):
    ts: str = Field(..., description="ISO-8601 client timestamp")
    name: str = Field(..., max_length=MAX_EVENT_NAME_LEN)
    payload: dict[str, Any] | None = None

    @field_validator("payload")
    @classmethod
    def _payload_size_cap(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is None:
            return v
        encoded = json.dumps(v, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_PAYLOAD_JSON_BYTES:
            raise ValueError("event payload exceeds 4 KB cap")
        return v


class EventBatch(BaseModel):
    visitor_id: str
    dataset_id: int | None = None
    kiosk_mode: Literal["chat", "full"]
    consent_tier: Literal["counts", "counts_text", "none"]
    events: list[TelemetryEvent] = Field(..., max_length=MAX_EVENTS_PER_BATCH)
    app_version: str | None = None

    @field_validator("visitor_id")
    @classmethod
    def _visitor_id_format(cls, v: str) -> str:
        if not VISITOR_ID_PATTERN.match(v):
            raise ValueError(
                "visitor_id must be 1–128 chars of [A-Za-z0-9_-]"
            )
        return v


@router.post(
    "/telemetry-events",
    status_code=status.HTTP_204_NO_CONTENT,
    # Anonymous append-only sink: a batch a second per address is far more
    # than the kiosk client sends and bounds what one visitor can write.
    dependencies=[Depends(rate_limited("telemetry-events", 60, 60))],
)
def ingest_telemetry_events(batch: EventBatch) -> Response:
    """Append a batch of telemetry events to a daily per-visitor JSONL file.

    `consent_tier == "none"` is accepted but discarded server-side so the
    client need not special-case it.
    """
    if batch.consent_tier == "none":
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    target_dir = TELEMETRY_EVENTS_PATH / today
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.error(f"telemetry events path {target_dir} not writable: {exc}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="telemetry events path not writable",
        ) from exc

    target = target_dir / f"{batch.visitor_id}.jsonl"
    received_at = datetime.now(timezone.utc).isoformat()
    base = {
        "visitor_id": batch.visitor_id,
        "dataset_id": batch.dataset_id,
        "kiosk_mode": batch.kiosk_mode,
        "consent_tier": batch.consent_tier,
        "app_version": batch.app_version,
        "received_at": received_at,
    }

    with target.open("a", encoding="utf-8") as fh:
        for ev in batch.events:
            row = {
                **base,
                "ts": ev.ts,
                "name": ev.name,
                "payload": ev.payload,
            }
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")

    return Response(status_code=status.HTTP_204_NO_CONTENT)

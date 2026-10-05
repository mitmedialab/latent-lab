"""SSE generator for agentic Q&A (streaming version of /qa-agent).

Runs run_agentic_qa in a background thread and pipes its on_event callbacks
into a generator that yields text/event-stream frames. See
docs/superpowers/specs/2026-05-28-qa-streaming-design.md.
"""
from __future__ import annotations

import json
import queue
import threading
from typing import Any, Dict, Generator, List, Optional

from sqlalchemy.orm import Session

from shared.utils.logging import get_logger

logger = get_logger()

_SENTINEL = object()


def _sse(name: str, payload: Dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


def stream_agentic_qa(
    dataset_id: int,
    query: str,
    chat_history: List[Dict[str, str]],
    session: Session,
    kiosk_mode: Optional[str] = None,
    displayed_dataset_ids: Optional[List[int]] = None,
    user: Any = None,
) -> Generator[str, None, None]:
    """Yield SSE frames for one agentic Q&A turn.

    Events emitted:
      tool_start  {name, preview}
      tool_end    {name, result_preview}
      text_delta  {chunk}
      done        {generated_answer, citations, topic_refs, ui_actions,
                   cited_object_ids, top_object_ids, model_id, stop,
                   iterations, usage}
      error       {message, status?}
    """
    event_q: queue.SimpleQueue = queue.SimpleQueue()

    def on_event(name: str, payload: Dict[str, Any]) -> None:
        event_q.put((name, payload))

    def _run() -> None:
        try:
            from agentic_qa import run_agentic_qa
            result, citations, topic_refs, ui_actions, highlight_object_ids, model_id = run_agentic_qa(
                dataset_id=dataset_id,
                query=query,
                chat_history=chat_history,
                session=session,
                on_event=on_event,
                kiosk_mode=kiosk_mode,
                displayed_dataset_ids=displayed_dataset_ids,
                user=user,
            )
            cited_object_ids = [c["object_id"] for c in citations]
            event_q.put((
                "done",
                {
                    "generated_answer": result.answer,
                    "citations": citations,
                    "topic_refs": topic_refs,
                    "ui_actions": ui_actions,
                    "cited_object_ids": cited_object_ids,  # one rep chunk per cited document
                    "top_object_ids": highlight_object_ids,  # every sister chunk → map highlight
                    "model_id": model_id,
                    "stop": result.stop,
                    "iterations": result.iterations,
                    "usage": result.usage,
                    "tool_trace": result.tool_trace,
                    "sources": [],
                },
            ))
        except NotImplementedError as exc:
            event_q.put(("error", {"message": str(exc), "status": 501}))
        except Exception as exc:
            logger.error(f"[qa-stream] dataset {dataset_id}: {exc}")
            event_q.put(("error", {"message": str(exc)}))
        finally:
            event_q.put(_SENTINEL)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()

    while True:
        item = event_q.get()
        if item is _SENTINEL:
            break
        name, payload = item
        yield _sse(name, payload)

    worker.join(timeout=10)

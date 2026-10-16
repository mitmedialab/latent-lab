"""Sub-step progress for long synchronous pipeline stages.

Deliberately dependency-light (stdlib + ``shared.utils.logging``) so unit
tests can import it without the heavyweight optional dependencies that
``processing_server.utils.data`` pulls in. See ``file_io.py``.

The legacy pipeline reports progress once per step, right before the step
starts (``send_progress_update``). Step 2 (``DOWNLOADING_DATA``) then runs
``get_data_from_folder`` in a worker thread (``asyncio.to_thread``) for the
whole of the parse — hours for a large corpus behind a serialised parser
service — and until this module nothing inside it reported, so the
``/progress`` record's ``last_updated`` froze at the step's entry and from
the outside a hung parser looked exactly like a slow one.

Two pieces fix that without touching the step-boundary contract:

- :class:`ThrottledProgress` turns ``(done, total)`` counts from inside the
  synchronous work into ``(fraction, message)`` reports, at most one every
  ``min_interval`` seconds plus the final one, so a 1,800-file corpus does
  not emit 1,800 WebSocket broadcasts and DB reads in a burst.
- :func:`threadsafe_reporter` bridges those reports from the worker thread
  back onto the event loop that owns the WebSocket and the progress cache
  (``asyncio.run_coroutine_threadsafe``), fire-and-forget: the worker never
  blocks on the loop, and a failure to report is logged, never raised into
  the ingest.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
from typing import Awaitable, Callable, Optional

from shared.utils.logging import get_logger

logger = get_logger()

# Minimum seconds between two non-final progress reports.
PROGRESS_MIN_INTERVAL = 2.0

ProgressReport = Callable[[float, str], None]


class ThrottledProgress:
    """Report ``(done, total)`` counts as throttled ``(fraction, message)`` calls.

    ``report(fraction, message)`` is invoked on the first call, whenever
    ``min_interval`` seconds have passed since the last report, and always on
    the final call (``done >= total``). Returns ``True`` when a report was
    sent so callers (and tests) can see the throttle at work.
    """

    def __init__(
        self,
        report: ProgressReport,
        *,
        label: str = "files parsed",
        prefix: str = "Preparing data",
        min_interval: float = PROGRESS_MIN_INTERVAL,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._report = report
        self._label = label
        self._prefix = prefix
        self._min_interval = min_interval
        self._clock = clock
        self._last: Optional[float] = None

    def __call__(self, done: int, total: int) -> bool:
        final = done >= total
        now = self._clock()
        if (
            not final
            and self._last is not None
            and now - self._last < self._min_interval
        ):
            return False
        self._last = now
        fraction = 1.0 if total <= 0 else min(1.0, max(0.0, done / total))
        self._report(fraction, f"{self._prefix} · {done}/{total} {self._label}")
        return True


def threadsafe_reporter(
    loop: asyncio.AbstractEventLoop,
    send: Callable[[float, str], Awaitable[None]],
) -> ProgressReport:
    """Return a sync ``report(fraction, message)`` usable from a worker thread.

    Each call schedules ``send(fraction, message)`` on ``loop`` and returns
    immediately. The coroutine's outcome is only logged: a progress report
    must never fail or stall the ingest that emits it. A cancelled send
    (``send_progress_update`` raises ``CancelledError`` when the dataset was
    deleted meanwhile) is silently dropped — the pipeline's own
    step-boundary guard handles the deletion.
    """

    def _log_outcome(fut: "concurrent.futures.Future[None]") -> None:
        try:
            fut.result()
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            pass
        except Exception as e:  # noqa: BLE001 — report, never raise
            logger.warning(f"Progress report failed: {type(e).__name__}: {e}")

    def report(fraction: float, message: str) -> None:
        coro = send(fraction, message)
        try:
            fut = asyncio.run_coroutine_threadsafe(coro, loop)
        except RuntimeError as e:  # loop closed / not running
            coro.close()  # never scheduled — don't leave an un-awaited coroutine
            logger.warning(f"Progress report dropped (no event loop): {e}")
            return
        fut.add_done_callback(_log_outcome)

    return report

"""Sub-step progress for the long synchronous ingest stage
(``processing_server.utils.step_progress``).

Step 2 of the legacy pipeline ran for hours with ``/progress``'s
``last_updated`` frozen at the step's entry. These tests pin the two pieces
that let it report from inside: the throttle that turns per-batch counts
into a bounded number of reports, and the bridge that carries a report from
the worker thread onto the event loop without ever failing the ingest.
"""

from __future__ import annotations

import asyncio
import logging
import threading

import pytest

from processing_server.utils.step_progress import (
    ThrottledProgress,
    threadsafe_reporter,
)


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


# ---------------------------------------------------------------------------
# ThrottledProgress
# ---------------------------------------------------------------------------


def test_first_report_goes_out_immediately_with_fraction_and_message():
    seen = []
    tp = ThrottledProgress(lambda f, m: seen.append((f, m)), clock=Clock())
    assert tp(0, 1783) is True
    assert seen == [(0.0, "Preparing data · 0/1783 files parsed")]


def test_reports_are_throttled_to_min_interval_except_the_final_one():
    seen = []
    clock = Clock()
    tp = ThrottledProgress(lambda f, m: seen.append((f, m)), min_interval=2.0, clock=clock)
    assert tp(0, 10)
    clock.t += 0.5
    assert tp(1, 10) is False  # within the interval → suppressed
    clock.t += 0.5
    assert tp(2, 10) is False
    clock.t += 1.0  # 2.0s since the last report
    assert tp(3, 10) is True
    clock.t += 0.1
    assert tp(10, 10) is True  # final always reports, however recent the last
    assert [f for f, _ in seen] == [0.0, 0.3, 1.0]
    assert seen[-1][1] == "Preparing data · 10/10 files parsed"


def test_fraction_is_clamped_and_an_empty_total_is_complete():
    seen = []
    tp = ThrottledProgress(lambda f, m: seen.append(f), clock=Clock())
    assert tp(0, 0) is True
    assert seen == [1.0]
    tp2 = ThrottledProgress(lambda f, m: seen.append(f), clock=Clock())
    tp2(12, 10)  # more done than total (unresolvable files counted once each)
    assert seen[-1] == 1.0


def test_label_and_prefix_are_configurable():
    seen = []
    tp = ThrottledProgress(
        lambda f, m: seen.append(m), label="pages read", prefix="Fetching", clock=Clock()
    )
    tp(3, 4)
    assert seen == ["Fetching · 3/4 pages read"]


# ---------------------------------------------------------------------------
# threadsafe_reporter
# ---------------------------------------------------------------------------


def test_report_from_a_worker_thread_runs_send_on_the_loop():
    async def main():
        loop = asyncio.get_running_loop()
        loop_thread = threading.current_thread()
        got = asyncio.Event()
        seen = []

        async def send(fraction, message):
            seen.append((threading.current_thread() is loop_thread, fraction, message))
            got.set()

        report = threadsafe_reporter(loop, send)
        # Call from a worker thread, exactly as get_data_from_folder does
        # under asyncio.to_thread; the call itself must not block on the loop.
        await asyncio.to_thread(report, 0.25, "Preparing data · 1/4 files parsed")
        await asyncio.wait_for(got.wait(), timeout=5)
        assert seen == [(True, 0.25, "Preparing data · 1/4 files parsed")]

    asyncio.run(main())


def test_send_failures_are_logged_not_raised(caplog):
    async def main():
        loop = asyncio.get_running_loop()
        done = asyncio.Event()

        async def send(fraction, message):
            try:
                raise ValueError("websocket gone")
            finally:
                loop.call_soon(done.set)

        report = threadsafe_reporter(loop, send)
        with caplog.at_level(logging.WARNING):
            await asyncio.to_thread(report, 0.5, "half")
            await asyncio.wait_for(done.wait(), timeout=5)
            await asyncio.sleep(0)  # let the done-callback run
        assert any("websocket gone" in r.getMessage() for r in caplog.records), caplog.text

    asyncio.run(main())


def test_a_cancelled_send_is_dropped_silently(caplog):
    """send_progress_update raises CancelledError when the dataset was
    deleted meanwhile; the worker thread must not see or log it — the
    pipeline's own step-boundary guard handles the deletion."""

    async def main():
        loop = asyncio.get_running_loop()
        done = asyncio.Event()

        async def send(fraction, message):
            loop.call_soon(done.set)
            raise asyncio.CancelledError("dataset deleted")

        report = threadsafe_reporter(loop, send)
        with caplog.at_level(logging.WARNING):
            await asyncio.to_thread(report, 0.5, "half")
            await asyncio.wait_for(done.wait(), timeout=5)
            await asyncio.sleep(0)
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING], caplog.text

    asyncio.run(main())


def test_report_after_the_loop_closed_is_dropped_not_raised(caplog):
    loop = asyncio.new_event_loop()
    loop.close()

    async def send(fraction, message):  # pragma: no cover — never scheduled
        pass

    report = threadsafe_reporter(loop, send)
    with caplog.at_level(logging.WARNING):
        report(0.5, "half")  # must not raise
    assert any("dropped" in r.getMessage() for r in caplog.records), caplog.text

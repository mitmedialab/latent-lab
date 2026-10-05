"""Exiting the processing server so its supervisor restarts it.

When the main loop gives up (MAX_CONSECUTIVE_ERRORS in a row), the process
is in a state it cannot repair from inside: for example, a database
connector that stops handing out connections to this one process while a
fresh process connects fine. The old shutdown path then waited, without a
limit, for in-flight builds that could never finish — so the process never
exited, the container stayed "Up", Docker's restart policy never fired, and
no pending dataset was picked up.

Where a supervisor restarts the process (``supervisor_restarts``),
``exit_for_restart`` ends it with a non-zero status regardless of what is
still running (``os._exit``: no atexit joins of executor threads, no
waiting on a blocked default executor). ``arm_exit_watchdog`` guarantees the
same outcome if the graceful steps before it hang. Boot recovery re-queues
whatever was mid-build when the container comes back.
"""
import logging
import os
import threading

from shared.utils.logging import get_logger

logger = get_logger()

EXIT_CODE = 1


def supervisor_restarts() -> bool:
    """True when something restarts this process after it exits: every
    Docker stack runs the processing server with ``restart: always``. The
    Electron launcher (LATENTLAB_SURFACE=electron — the Latent Lab and
    filescape DMGs) does not respawn it, so there an early exit would only
    cut short builds that could still finish; the caller keeps the old
    wait-for-everything shutdown instead."""
    from shared.app_registry import SURFACE_ELECTRON, get_active_surface

    return get_active_surface() != SURFACE_ELECTRON


def exit_for_restart(reason: str) -> None:
    logger.error(f"Processing server exiting (status {EXIT_CODE}) so it is restarted: {reason}")
    logging.shutdown()  # flush every handler before the hard exit
    os._exit(EXIT_CODE)


def arm_exit_watchdog(seconds: float, reason: str) -> threading.Timer:
    """Call ``exit_for_restart`` from a daemon thread after ``seconds``,
    unless the process exits first."""
    timer = threading.Timer(
        seconds, exit_for_restart, args=(f"{reason} (graceful shutdown took over {seconds:.0f}s)",)
    )
    timer.daemon = True
    timer.start()
    return timer

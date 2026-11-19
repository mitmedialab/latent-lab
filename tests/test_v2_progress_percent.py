"""The v2 /progress percentage never reads 100 while work remains.

The home screen treats ``progress == 100`` as "the build finished" and
reloads the dataset list. A large build is ~100k per-item jobs and then a
few long ones, so the plain done/total ratio rounded to 100 for the hours
labelling ran and the list reloaded on every poll.
"""
from pathlib import Path

import pytest


def _load():
    try:
        from app_server import serving_v2

        return serving_v2.progress_percent
    except Exception:  # noqa: BLE001 - heavy imports missing in a bare env
        # Pull the pure helper out of the source without the module's imports.
        src = (Path(__file__).resolve().parents[1] / "app_server" / "serving_v2.py").read_text()
        start = src.index("def progress_percent(")
        end = src.index("\ndef get_progress(")
        ns: dict = {}
        exec(src[start:end], ns)  # noqa: S102 - our own source
        return ns["progress_percent"]


progress_percent = _load()


def test_no_jobs_is_zero():
    assert progress_percent({"queued": 0, "running": 0, "done": 0, "failed": 0}) == 0


def test_mid_build_is_the_plain_ratio():
    assert progress_percent({"queued": 50, "running": 0, "done": 50}) == 50


@pytest.mark.parametrize(
    "totals",
    [
        {"queued": 2, "running": 1, "done": 99958, "failed": 0},
        {"queued": 0, "running": 1, "done": 99960},
        {"queued": 1, "running": 0, "done": 100000},
    ],
)
def test_never_100_while_a_job_is_queued_or_running(totals):
    assert progress_percent(totals) == 99


def test_100_once_nothing_is_active():
    assert progress_percent({"queued": 0, "running": 0, "done": 99961}) == 100

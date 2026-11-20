"""The home tile names how many clusters are labelled during a top-down build.

The build is one job, so the job count read "Labelling · 0/1 topic sets" for
hours on a large local-model build, which looked hung. ``get_progress`` now
counts the building set's committed nodes against the tree size the build
stamps in ``params["nodes"]``. Pure: a stub session, no database.
"""

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    from app_server import serving_v2 as sv2
except Exception as exc:  # pragma: no cover - dependency-light environments
    pytest.skip(f"serving_v2 not importable here: {exc}", allow_module_level=True)


class _Query:
    def __init__(self, session, entity):
        self.session, self.entity = session, entity

    def filter(self, *a, **k):
        return self

    def group_by(self, *a):
        return self

    def order_by(self, *a):
        return self

    def all(self):
        return self.session.job_rows

    def first(self):
        if self.session.fail:
            raise RuntimeError("no such table")
        return self.session.topic_set

    def scalar(self):
        return self.session.labelled


class _Session:
    def __init__(self, job_rows, topic_set=None, labelled=0, fail=False):
        self.job_rows, self.topic_set, self.labelled, self.fail = job_rows, topic_set, labelled, fail
        self.rolled_back = False

    def query(self, *entities):
        return _Query(self, entities)

    def rollback(self):
        self.rolled_back = True


JOBS = [("embed", "done", 500), ("topics_top_down", "running", 1), ("finalize_ingest", "queued", 1)]
DATASET = types.SimpleNamespace(id=3, status="processing")


def _set(nodes):
    return types.SimpleNamespace(id=9, params={"nodes": nodes})


def test_labelling_message_counts_clusters_while_the_build_runs():
    progress = sv2.get_progress(_Session(JOBS, _set(1494), labelled=312), DATASET)
    assert progress["step"] == 7
    assert progress["message"] == "Labelling · 312/1494 clusters"
    assert progress["progress"] < 100


def test_falls_back_to_the_job_count_without_a_building_set_or_a_tree_size():
    for session in (
        _Session(JOBS, None),
        _Session(JOBS, _set(0), labelled=5),
        _Session(JOBS, types.SimpleNamespace(id=9, params=None)),
    ):
        assert sv2.get_progress(session, DATASET)["message"] == "Labelling · 0/1 topic sets"


def test_a_database_error_never_breaks_the_progress_document():
    session = _Session(JOBS, fail=True)
    assert sv2.get_progress(session, DATASET)["message"] == "Labelling · 0/1 topic sets"
    assert session.rolled_back


def test_a_queued_build_and_other_stages_keep_their_own_wording():
    queued = [("embed", "done", 5), ("topics_top_down", "queued", 1)]
    assert sv2.get_progress(_Session(queued, _set(10), 3), DATASET)["message"] == "Labelling · 0/1 topic sets"
    embedding = [("embed", "done", 5), ("embed", "queued", 5), ("topics_top_down", "running", 1)]
    assert sv2.get_progress(_Session(embedding, _set(10), 3), DATASET)["message"] == "Embedding · 5/10 items"


def test_the_count_never_exceeds_the_tree_size():
    assert sv2.labelling_progress(_Session(JOBS, _set(10), labelled=12), 3) == (10, 10)

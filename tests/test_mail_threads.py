"""Conversation threads as trajectories (ADR-082 addendum,
``shared/analysis/threads.py``).

The pure half (grouping, the context blend, the root Message-ID) runs
anywhere. The stored half runs against a pgvector Postgres
(``TEST_DATABASE_URL``): the real queue and the real ``thread_trajectories``
job over a seeded mail dataset, read back through ``serving_v2.get_data`` —
the rows the map draws.

Pinned: threads need no re-embedding (item vectors are byte-identical after
a run), a thread's first message keeps its own position, later ones sit
where the blended vector lands under the PROMOTED layout's model, a second
run is a no-op, a new message moves only its own thread, positions of a
layout that is no longer promoted are ignored (the line survives), a run
that raises never fails the job, and every other dataset is untouched.
"""

import datetime
import os
import sys

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)
SCRATCH_DB = "latentlab_mail_threads_test"


def _day(n: int) -> datetime.datetime:
    return datetime.datetime(2026, 3, 1) + datetime.timedelta(days=n)


def _meta(subject: str, ref: str = "") -> dict:
    sys.path.insert(0, os.path.join(REPO, "processing_server"))
    from utils.emlx import thread_subject

    meta = {"subject": subject, "thread": thread_subject(subject)}
    if ref:
        meta["thread_ref"] = ref
    return meta


# ─────────────────────────────────────────────────────────────────────
# Pure
# ─────────────────────────────────────────────────────────────────────

def test_replies_join_the_message_before_them_in_date_order():
    from shared.analysis.threads import group_threads

    rows = [
        (3, _meta("RE: Robot arm"), _day(2)),
        (1, _meta("Robot arm"), _day(0)),
        (2, _meta("Re: Robot arm"), _day(1)),
        (4, _meta("Lunch"), _day(1)),
    ]
    assert group_threads(rows) == [[1, 2, 3]]


def test_a_repeated_subject_without_a_reply_is_not_a_conversation():
    from shared.analysis.threads import group_threads

    rows = [(i, _meta("Weekly digest"), _day(7 * i)) for i in range(1, 6)]
    assert group_threads(rows) == []
    # One reader answering one issue joins that issue only.
    rows.append((9, _meta("Re: Weekly digest"), _day(15)))
    assert group_threads(rows) == [[2, 9]]


def test_a_long_silence_starts_a_new_conversation():
    from shared.analysis.threads import SUBJECT_GAP_DAYS, group_threads

    rows = [
        (1, _meta("Hello"), _day(0)),
        (2, _meta("Re: Hello"), _day(1)),
        (3, _meta("Re: Hello"), _day(1 + SUBJECT_GAP_DAYS + 1)),
    ]
    assert group_threads(rows) == [[1, 2]]


def test_header_refs_group_whatever_the_subject_says():
    from shared.analysis.threads import group_threads

    rows = [
        (1, _meta("Budget", "root@a"), _day(0)),
        (2, _meta("Budget (was: numbers)", "root@a"), _day(1)),
        # Same subject, another conversation: the headers keep them apart.
        (3, _meta("Budget", "other@b"), _day(2)),
        (4, _meta("Re: Budget", "other@b"), _day(3)),
    ]
    assert group_threads(rows) == [[1, 2], [3, 4]]


def test_a_new_reply_joins_a_thread_mapped_before_refs_existed():
    from shared.analysis.threads import group_threads

    rows = [
        (1, _meta("Site visit"), _day(0)),
        (2, _meta("Re: Site visit"), _day(1)),
        (7, _meta("Re: Site visit", "root@x"), _day(2)),
    ]
    assert group_threads(rows) == [[1, 2, 7]]


def test_undated_and_subjectless_messages_never_crash_or_group():
    from shared.analysis.threads import group_threads

    rows = [(1, None, None), (2, {}, None), (3, {"subject": "Re:", "thread": ""}, None)]
    assert group_threads(rows) == []


def test_context_blend_keeps_the_first_and_halves_the_past():
    import numpy as np

    from shared.analysis.threads import context_vectors

    out = context_vectors([[1.0, 0.0], [0.0, 1.0], [0.0, 1.0]])
    assert out[0].tolist() == [1.0, 0.0]
    # Step 1: half each, rescaled to the message's own length.
    assert np.allclose(out[1], [2 ** -0.5, 2 ** -0.5], atol=1e-6)
    # Step 2 leans further to what the thread now says.
    assert out[2][1] > out[1][1] and out[2][0] < out[1][0]
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0, atol=1e-6)
    assert context_vectors([]).shape[0] == 0


def test_thread_root_reads_references_then_in_reply_to_then_itself():
    sys.path.insert(0, os.path.join(REPO, "processing_server"))
    from utils.emlx import parse_emlx_bytes, thread_root

    assert thread_root("<root@a> <mid@a>", "<mid@a>", "leaf@a") == "root@a"
    assert thread_root("", "<mid@a>", "leaf@a") == "mid@a"
    assert thread_root("", "", "<leaf@a>") == "leaf@a"
    assert thread_root("garbage", "", "") == ""

    message = (
        b"From: A <a@example.com>\r\nTo: b@example.com\r\nSubject: Re: Plan\r\n"
        b"Message-ID: <leaf@example.com>\r\nReferences: <root@example.com> <mid@example.com>\r\n"
        b"In-Reply-To: <mid@example.com>\r\nDate: Mon, 02 Mar 2026 10:00:00 +0000\r\n"
        b"Content-Type: text/plain\r\n\r\nAgreed.\r\n"
    )
    mail = parse_emlx_bytes(str(len(message)).encode() + b"\n" + message)
    assert mail.ok and mail.thread_ref == "root@example.com"


def test_threads_are_only_for_mail_and_can_be_switched_off():
    from types import SimpleNamespace as NS

    from shared.analysis.threads import threads_enabled

    assert threads_enabled(NS(source_type="apple_mail", settings=None))
    assert threads_enabled(NS(source_type="apple_mail", settings={"mail_threads": True}))
    assert not threads_enabled(NS(source_type="apple_mail", settings={"mail_threads": False}))
    assert not threads_enabled(NS(source_type="folder", settings={}))
    assert not threads_enabled(NS(source_type=None, settings={}))


# ─────────────────────────────────────────────────────────────────────
# Stored (pgvector Postgres)
# ─────────────────────────────────────────────────────────────────────

WORDS = ("robot", "arm", "budget", "lunch", "digest")


def _fake_embed(space, texts):
    out = []
    for text in texts:
        low = text.lower()
        out.append([float(low.count(w)) + 0.01 * (i + 1) for i, w in enumerate(WORDS)])
    return out


# (native id, subject, body, day, thread_ref)
MAIL = [
    ("a0", "Robot arm", "robot robot arm arm gripper", 0, ""),
    ("a1", "Re: Robot arm", "the budget budget for it", 1, ""),
    ("a2", "RE: Robot arm", "lunch lunch to talk it over", 2, ""),
    ("n1", "Weekly digest", "digest digest digest", 0, ""),
    ("n2", "Weekly digest", "digest digest", 7, ""),
    ("b0", "Numbers", "budget budget budget", 3, "root@b"),
    ("b1", "Numbers, revised", "budget robot", 4, "root@b"),
    ("solo", "Lunch", "lunch", 5, ""),
]


@pytest.fixture(scope="module")
def db():
    import sqlalchemy as sa
    from sqlalchemy.orm import sessionmaker

    base, _, _name = TEST_DB_URL.rpartition("/")
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
        conn.execute(sa.text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    admin.dispose()
    engine = sa.create_engine(f"{base}/{SCRATCH_DB}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))

    from shared.database.database import Base
    from shared.database.v2.models import V2Base

    Base.metadata.create_all(engine)
    V2Base.metadata.create_all(engine)
    yield {"engine": engine, "S": sessionmaker(bind=engine, expire_on_commit=False)}
    engine.dispose()
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
    admin.dispose()


def _deliveries(rows):
    from shared.ingest import ItemDelivery

    return [
        ItemDelivery(
            native_id=native_id, text=f"{subject}\n\n{body}", title=subject,
            event_date=_day(day), metadata=_meta(subject, ref),
        )
        for native_id, subject, body, day, ref in rows
    ]


@pytest.fixture(scope="module")
def mail(db):
    """A mail dataset built by the real queue: items, vectors, a promoted
    PCA layout. Threads not computed yet."""
    from _pytest.monkeypatch import MonkeyPatch

    from shared.analysis import enqueue_projection_for_batch
    from shared.database.database import Dataset
    from shared.database.v2.models import EmbeddingSpace, Source
    from shared.ingest import drain_queue_sync, ingest_batch_sync, steps

    patch = MonkeyPatch()
    patch.setattr(steps, "_embed_texts", _fake_embed)
    patch.setattr(steps, "_set_dataset_status", lambda *a, **k: None)
    S = db["S"]
    with S() as s:
        dataset = Dataset(
            name="Mail", slug="mail-threads", description="", public=False,
            owner_id="1", owner_email="owner@example.com",
            data_type="live_folder", source_type="apple_mail",
            status="complete", settings={"engine": "v2"},
        )
        s.add(dataset)
        s.flush()
        source = Source(dataset_id=dataset.id, adapter_type="apple_mail")
        space = EmbeddingSpace(dataset_id=dataset.id, provider="test", model="f5", dims=0)
        s.add_all([source, space])
        s.commit()
        world = {"S": S, "dataset_id": dataset.id, "source_id": source.id, "space_id": space.id}
    result = ingest_batch_sync(S, world["source_id"], _deliveries(MAIL), world["space_id"], snapshot=False)
    with S() as s:
        enqueue_projection_for_batch(s, world["dataset_id"], world["space_id"], result)
    drain_queue_sync(S)
    world["patch"] = patch
    yield world
    patch.undo()


def _ids(world) -> dict:
    from shared.database.v2.models import Item

    with world["S"]() as s:
        return {
            native: item_id
            for native, item_id in s.query(Item.native_id, Item.id).filter(
                Item.dataset_id == world["dataset_id"], Item.lifecycle == "active"
            )
        }


def _rows(world) -> dict:
    """The map's rows by native id, through the real serving code."""
    sys.path.insert(0, os.path.join(REPO, "app_server"))
    import serving_v2
    from shared.database.database import Dataset

    by_wire = {serving_v2.to_wire_id(i): n for n, i in _ids(world).items()}
    with world["S"]() as s:
        dataset = s.get(Dataset, world["dataset_id"])
        return {by_wire[row["id"]]: row for row in serving_v2.get_data(s, dataset)}


def _run(world, **kwargs):
    from shared.analysis.threads import maybe_enqueue_thread_trajectories
    from shared.database.database import Dataset
    from shared.ingest import drain_queue_sync

    with world["S"]() as s:
        dataset = s.get(Dataset, world["dataset_id"])
        job = maybe_enqueue_thread_trajectories(s, dataset, idle=True, **kwargs)
        s.commit()
        job_id = job.id if job is not None else None
    drain_queue_sync(world["S"])
    if job_id is None:
        return None
    from shared.database.v2.models import Job

    with world["S"]() as s:
        row = s.get(Job, job_id)
        assert row.state == "done", (row.state, row.error)
        return row.result


def _vectors(world) -> dict:
    from shared.database.v2.models import Item, ItemEmbedding

    with world["S"]() as s:
        return {
            item_id: [float(v) for v in vector]
            for item_id, vector in s.query(ItemEmbedding.item_id, ItemEmbedding.vector)
            .join(Item, Item.id == ItemEmbedding.item_id)
            .filter(Item.dataset_id == world["dataset_id"])
        }


@needs_db
def test_rows_are_untouched_before_the_threads_are_computed(mail):
    rows = _rows(mail)
    assert len(rows) == len(MAIL)
    assert all(row["sisters"] is None and row["thread_step"] is None for row in rows.values())


@needs_db
def test_threads_are_placed_by_the_conversation_so_far_without_re_embedding(mail):
    import numpy as np

    sys.path.insert(0, os.path.join(REPO, "app_server"))
    import serving_v2
    from shared.analysis import get_promoted_projection
    from shared.analysis.projection import _pca_transform
    from shared.analysis.threads import context_vectors

    own = {name: (row["x"], row["y"]) for name, row in _rows(mail).items()}
    before = _vectors(mail)
    result = _run(mail)
    assert result["threads"] == 2 and result["members"] == 5 and result["placed"] == 3
    assert _vectors(mail) == before  # nothing was embedded again

    ids = _ids(mail)
    rows = _rows(mail)
    a = serving_v2.to_wire_id(ids["a0"])
    assert [rows[n]["sisters"] for n in ("a0", "a1", "a2")] == [a, a, a]
    assert [rows[n]["thread_step"] for n in ("a0", "a1", "a2")] == [0, 1, 2]
    assert rows["b0"]["sisters"] == rows["b1"]["sisters"] == serving_v2.to_wire_id(ids["b0"])
    for loner in ("n1", "n2", "solo"):
        assert rows[loner]["sisters"] is None
        assert (rows[loner]["x"], rows[loner]["y"]) == own[loner]

    # The first message stays where its own text puts it …
    assert (rows["a0"]["x"], rows["a0"]["y"]) == own["a0"]
    # … and each later one sits where the blend lands under the layout.
    with mail["S"]() as s:
        promoted = get_promoted_projection(s, mail["dataset_id"])
        trail = context_vectors([before[ids[n]] for n in ("a0", "a1", "a2")])
        expected = _pca_transform(promoted.model_blob, [list(map(float, v)) for v in trail])
    for step, name in enumerate(("a0", "a1", "a2")):
        if step:
            assert np.allclose([rows[name]["x"], rows[name]["y"]], expected[step], atol=1e-6)
            assert not np.allclose([rows[name]["x"], rows[name]["y"]], own[name], atol=1e-6)

    # The first-paint overview previews the same positions.
    from shared.database.database import Dataset

    with mail["S"]() as s:
        overview = serving_v2.get_bounds(s, s.get(Dataset, mail["dataset_id"]))["overview"]
    preview = {point[0]: (point[1], point[2]) for point in overview}
    assert np.allclose(preview[rows["a2"]["id"]], [rows["a2"]["x"], rows["a2"]["y"]])


@needs_db
def test_a_second_run_has_nothing_to_do(mail):
    assert _run(mail) is None


@needs_db
def test_a_new_message_moves_only_its_own_thread(mail):
    from shared.analysis import enqueue_projection_for_batch
    from shared.ingest import drain_queue_sync, ingest_batch_sync

    before = _rows(mail)
    more = [("a3", "Re: Robot arm", "digest digest of the plan", 3, "")]
    result = ingest_batch_sync(
        mail["S"], mail["source_id"], _deliveries(more), mail["space_id"], snapshot=False
    )
    with mail["S"]() as s:
        enqueue_projection_for_batch(s, mail["dataset_id"], mail["space_id"], result)
    drain_queue_sync(mail["S"])

    outcome = _run(mail)
    assert outcome["threads"] == 2 and outcome["recomputed_threads"] == 1
    assert outcome["placed"] == 3  # a1, a2, a3 — the b thread is left alone
    rows = _rows(mail)
    assert rows["a3"]["sisters"] == rows["a0"]["sisters"] and rows["a3"]["thread_step"] == 3
    for name in ("a0", "a1", "a2", "b0", "b1", "n1", "solo"):
        assert (rows[name]["x"], rows[name]["y"]) == (before[name]["x"], before[name]["y"])


@needs_db
def test_refreshed_metadata_regroups_although_the_stamp_is_the_same(mail):
    from shared.database.v2.models import Item

    ids = _ids(mail)
    with mail["S"]() as s:
        for name in ("n1", "n2"):
            item = s.get(Item, ids[name])
            item.item_metadata = {**item.item_metadata, "thread_ref": "digest@list"}
        s.commit()
    assert _run(mail) is None  # the stamp cannot see a metadata refresh
    outcome = _run(mail, refreshed=True)
    assert outcome["threads"] == 3
    rows = _rows(mail)
    assert rows["n1"]["sisters"] == rows["n2"]["sisters"] is not None


@needs_db
def test_positions_of_a_layout_no_longer_promoted_are_ignored(mail):
    from shared.analysis.threads import CONTEXT_METHOD, _variant

    placed = _rows(mail)["a2"]
    with mail["S"]() as s:
        context = _variant(s, mail["dataset_id"], CONTEXT_METHOD)
        real = dict(context.params)
        context.params = {**real, "base_projection_id": -1}
        s.commit()
    stale = _rows(mail)["a2"]
    assert stale["sisters"] == placed["sisters"]  # the line survives
    assert (stale["x"], stale["y"]) != (placed["x"], placed["y"])  # its own position
    with mail["S"]() as s:
        _variant(s, mail["dataset_id"], CONTEXT_METHOD).params = real
        s.commit()


@needs_db
def test_switching_threads_off_serves_every_message_on_its_own(mail):
    from shared.database.database import Dataset

    with mail["S"]() as s:
        dataset = s.get(Dataset, mail["dataset_id"])
        dataset.settings = {**dataset.settings, "mail_threads": False}
        s.commit()
    try:
        assert all(row["sisters"] is None for row in _rows(mail).values())
        assert _run(mail) is None
    finally:
        with mail["S"]() as s:
            dataset = s.get(Dataset, mail["dataset_id"])
            dataset.settings = {"engine": "v2"}
            s.commit()


@needs_db
def test_a_run_that_raises_is_not_a_failed_job_and_is_not_retried_every_sync(mail, monkeypatch):
    from shared.analysis import threads
    from shared.database.database import Dataset
    from shared.ingest import drain_queue_sync, ingest_batch_sync
    from shared.analysis import enqueue_projection_for_batch

    more = [("b2", "Re: Numbers", "budget lunch", 6, "root@b")]
    result = ingest_batch_sync(
        mail["S"], mail["source_id"], _deliveries(more), mail["space_id"], snapshot=False
    )
    with mail["S"]() as s:
        enqueue_projection_for_batch(s, mail["dataset_id"], mail["space_id"], result)
    drain_queue_sync(mail["S"])

    def _boom(projection, vectors):
        raise RuntimeError("model missing from storage")

    monkeypatch.setattr(threads, "_transform", _boom)
    outcome = _run(mail)  # asserts the job row is 'done'
    assert "model missing" in outcome["failed"]
    with mail["S"]() as s:
        assert s.get(Dataset, mail["dataset_id"]).status == "complete"
    assert _run(mail) is None  # same stamp: left alone until the dataset changes
    assert _rows(mail)["a2"]["sisters"] is not None  # what was there still serves


@needs_db
def test_another_source_type_never_gets_threads(mail):
    from shared.analysis.threads import maybe_enqueue_thread_trajectories, thread_assignments
    from shared.database.database import Dataset

    with mail["S"]() as s:
        dataset = s.get(Dataset, mail["dataset_id"])
        dataset.source_type = "folder"
        s.commit()
    try:
        with mail["S"]() as s:
            dataset = s.get(Dataset, mail["dataset_id"])
            assert maybe_enqueue_thread_trajectories(s, dataset, idle=True) is None
            assert thread_assignments(s, dataset, list(_ids(mail).values())) == {}
        assert all(row["sisters"] is None for row in _rows(mail).values())
    finally:
        with mail["S"]() as s:
            s.get(Dataset, mail["dataset_id"]).source_type = "apple_mail"
            s.commit()

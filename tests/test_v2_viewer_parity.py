"""Viewer parity for v2-engine datasets (ADR-078 follow-up, phases A–B):
the dataset-page and home-screen endpoints that used to read only legacy
tables, exercised against the REAL app on pgvector Postgres with a v2
dataset built by the real queue (fake embedder, fake cluster labeller).

- ``GET /dataset`` counts v2 items (``num_objects`` was 0 for every v2 tile);
- ``GET /dataset/{id}/progress`` answers from the job table: stage ladder
  while building, "Complete" at the end, the root failure on error, and a
  loud "waiting for a job worker" when nothing is queued or running;
- ``GET /dataset/{id}/search`` (the search bar) places the query in the
  promoted layout with the projection model, k-NN fallback included, and
  no longer 404s with "No primary reducer";
- ``GET /dataset/{id}/cluster-labels`` serves the topic set's membership
  as cluster labels (wire ids, inverted hierarchy levels, echoed method)
  and ``/data`` rows carry matching ``cluster`` / ``*_cluster_topic`` fields,
  so the clustering views colour and list v2 points;
- ``GET /dataset/{id}/metadata`` (the id route) has the slug route's v2 branch;
- ``POST /dataset/{id}/summarize`` reads chunk text by wire id;
- ``GET /dataset/{id}/object-embeddings`` serves primary-space vectors;
- ``GET /dataset/{id}/content/{wire_id}`` redirects to the item link or
  serves a ``file://`` link from disk.

Later phases (C–O) add the chat agent's tools, `/append`, thumbnails,
the timeline field, the Organized Grid, semantic axes, comparative
overlays in every engine pairing, the Convergence Lens across engines,
synthetic ideas and the concept-projection slider on v2.

ACL is checked on every new branch. Same harness as test_app_server_auth
(own scratch database). Skips without TEST_DATABASE_URL.
"""

from __future__ import annotations

import datetime
import importlib
import importlib.util
import os
import sys
import types

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("pgvector")
pytest.importorskip("numpy")

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)
SCRATCH_DB = "latentlab_v2_viewer_test"
AUTH_SECRET = os.environ.setdefault(
    "AUTH_SECRET", "viewer-suite-secret-0123456789abcdef0123456789abcdef"
)


def _scratch_url():
    base, _, _db = (TEST_DB_URL or "").rpartition("/")
    return f"{base}/{SCRATCH_DB}"


class _Anything:
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Anything()

    def __getattr__(self, item):
        return _Anything()


def _permissive_module(name):
    mod = types.ModuleType(name)
    mod.__getattr__ = lambda item: _Anything()  # PEP 562
    return mod


_STUB_NAMES = [
    "torch", "torch.nn", "torch.nn.functional", "transformers", "PIL", "PIL.Image",
    "playwright", "playwright.async_api", "lap", "notion_client",
]


def _install_stubs():
    for name in _STUB_NAMES:
        if name not in sys.modules:
            sys.modules[name] = _permissive_module(name)
    sys.modules["torch"].nn = sys.modules["torch.nn"]
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
    sys.modules["torch"].Tensor = type("Tensor", (), {})
    sys.modules["torch"].__version__ = "0.0.0-stub"


def _mint_session_jwt(user_id: int, email: str) -> str:
    import jwt as pyjwt

    return pyjwt.encode(
        {
            "sub": str(user_id),
            "email": email,
            "name": email.split("@")[0],
            "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1),
        },
        AUTH_SECRET,
        algorithm="HS256",
    )


def _h(world, who):
    return {"Authorization": f"Bearer {_mint_session_jwt(world[who]['id'], world[who]['email'])}"}


# Six rows in two obvious groups (the fake embedder puts "space" rows and
# "kitchen" rows far apart), so k-means with k=2 splits them cleanly.
CSV = (
    "Title,Description,Link,Team\n"
    "Orbit,Satellites and rockets in low earth orbit around the planet,https://x/1,4\n"
    "Lander,Rockets landing on the moon and mars with new engines,https://x/2,7\n"
    "Probe,Deep space probes and satellites exploring the outer planets,https://x/3,4\n"
    "Bread,Baking sourdough bread in a home kitchen oven every weekend,https://x/4,2\n"
    "Soup,Simmering vegetable soup and stock in the kitchen all afternoon,https://x/5,2\n"
    "Cake,Kitchen tips for baking a layered chocolate cake with frosting,https://x/6,3\n"
)
SPACE_WORDS = ("orbit", "rocket", "satellite", "moon", "mars", "space", "planet", "probe")
KITCHEN_WORDS = ("kitchen", "baking", "bread", "soup", "cake", "oven", "stock", "frosting")


def _fake_embed(space, texts):
    out = []
    for t in texts:
        low = t.lower()
        a = sum(low.count(w) for w in SPACE_WORDS)
        b = sum(low.count(w) for w in KITCHEN_WORDS)
        out.append([float(a), float(b), float(len(low) % 5) / 10.0])
    return out


def _fake_label(samples):
    titles = sorted(s["title"] for s in samples)
    return "cluster:" + "+".join(titles)


@pytest.fixture(scope="module")
def world():
    import sqlalchemy as sa
    from sqlalchemy.orm import sessionmaker

    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
        conn.execute(sa.text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    admin.dispose()

    from urllib.parse import urlparse

    parsed = urlparse((TEST_DB_URL or "").replace("postgresql+pg8000", "postgresql"))
    os.environ.update(
        {
            "DB_LOCAL": "true",
            "DB_HOST": parsed.hostname or "localhost",
            "DB_PORT": str(parsed.port or 5432),
            "DB_USER": parsed.username or "postgres",
            "DB_PASSWORD": parsed.password or "",
            "DB_NAME": SCRATCH_DB,
            "OBJECT_STORAGE_TYPE": "minio",
            "STORAGE_HOST": "localhost:59999",
            "MINIO_ROOT_USER": "x",
            "MINIO_ROOT_PASSWORD": "x",
            "EMBEDDING_PROVIDER": "openai",
            "EMBEDDING_MODEL": "fake-embed-model",
            "OPENAI_API_KEY": "sk-test-not-real",
            "LATENTLAB_APP": "platform",
        }
    )
    os.environ.pop("LATENTLAB_DEFAULT_ENGINE", None)
    scratch = sa.create_engine(_scratch_url())
    with scratch.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))

    _install_stubs()
    from tests.conftest import evict_pathless_shared_stubs

    evict_pathless_shared_stubs()
    import shared.database.database as legacy_db
    from shared.database.database import Base
    from shared.database.v2.models import V2Base

    Base.metadata.create_all(scratch)
    V2Base.metadata.create_all(scratch)
    S = sessionmaker(bind=scratch, expire_on_commit=False)
    old_session_local = legacy_db.SessionLocal
    legacy_db.SessionLocal = S

    def _is_helper_ns(mod):
        return (
            mod == "utils" or mod.startswith("utils.")
            or mod == "format" or mod.startswith("format.")
        )

    saved_sys_path = list(sys.path)
    saved_helper_modules = {m: sys.modules[m] for m in list(sys.modules) if _is_helper_ns(m)}
    for mod in saved_helper_modules:
        del sys.modules[mod]
    sys.path = [p for p in sys.path if "processing_server" not in p]
    sys.path.insert(0, os.path.join(REPO, "app_server"))
    main = importlib.import_module("main")

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)

    # Storage is never contacted: raw-batch retention is best-effort and
    # logs on failure, but keep the test log quiet and deterministic.
    import shared.ingest as ingest_pkg
    from shared.ingest import raw_batches

    raw_batches.persist_raw_batch = lambda session, source, deliveries, replace=False: None
    ingest_pkg.persist_raw_batch = raw_batches.persist_raw_batch
    main.upload_csv = lambda csv_string, name: True

    from shared.database.models.auth import User

    with S() as s:
        u1 = User(email="owner@example.com", settings={})
        u2 = User(email="stranger@example.com", settings={})
        s.add_all([u1, u2])
        s.commit()
        ctx = {
            "S": S,
            "client": client,
            "main": main,
            "u1": {"id": u1.id, "email": u1.email},
            "u2": {"id": u2.id, "email": u2.email},
        }
    yield ctx

    legacy_db.SessionLocal = old_session_local
    sys.path[:] = saved_sys_path
    for mod in [m for m in list(sys.modules) if _is_helper_ns(m)]:
        del sys.modules[mod]
    sys.modules.update(saved_helper_modules)
    scratch.dispose()
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(
            sa.text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{SCRATCH_DB}' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
    admin.dispose()


@pytest.fixture(scope="module")
def mp():
    """A module-scoped monkeypatch (the fake embedder + labeller must stay
    in place for every test that re-embeds a query)."""
    from _pytest.monkeypatch import MonkeyPatch

    m = MonkeyPatch()
    yield m
    m.undo()


@pytest.fixture(scope="module")
def ds(world, mp):
    """One v2 dataset, fully built by the real queue: items, chunks,
    embeddings, PCA layout, a top-down topic set with two clusters."""
    from shared.analysis import topics_top_down
    from shared.ingest import drain_queue_sync, steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    mp.setattr(topics_top_down, "_llm_label_cluster", _fake_label)
    body = {
        "name": "v2 viewer", "slug": "v2-viewer", "description": "projects", "public": False,
        "topics": [], "csv_string": CSV,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    drain_queue_sync(world["S"])
    from shared.database.database import Dataset

    with world["S"]() as s:
        row = s.query(Dataset).filter(Dataset.slug == "v2-viewer").one()
        assert row.status == "complete", row.status
        return {"id": row.id, "slug": row.slug}


def _rows(world, ds):
    r = world["client"].get(f"/dataset/slug/{ds['slug']}/data", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    return r.json()


# ─────────────────────────────────────────────────────────────────────
# Home screen: counts + progress
# ─────────────────────────────────────────────────────────────────────

def test_dataset_list_counts_v2_items(world, ds):
    r = world["client"].get("/dataset", headers=_h(world, "u1"))
    assert r.status_code == 200
    row = next(d for d in r.json() if d["id"] == ds["id"])
    assert row["num_objects"] == 6
    # The single-row GET agents poll after an upload agrees with the list.
    one = world["client"].get(f"/dataset/{ds['id']}", headers=_h(world, "u1"))
    assert one.status_code == 200 and one.json()["num_objects"] == 6
    assert world["client"].get("/dataset/999999", headers=_h(world, "u1")).status_code == 404


def test_progress_complete_dataset(world, ds):
    r = world["client"].get(f"/dataset/{ds['id']}/progress", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["engine"] == "v2"
    assert body["step"] == body["total_steps"] and body["progress"] == 100
    assert body["message"] == "Complete"
    assert body["jobs"]["done"] > 0 and body["jobs"]["failed"] == 0


def test_progress_while_building_and_when_no_worker(world, mp):
    """A second dataset that is NOT drained: the tile reads the first stage
    with queued work; with its jobs gone it says a worker is missing."""
    from shared.database.database import Dataset
    from shared.database.v2.models import Job
    from shared.ingest import steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    body = {
        "name": "v2 building", "slug": "v2-building", "description": "d", "public": False,
        "topics": [], "csv_string": CSV,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        did = s.query(Dataset).filter(Dataset.slug == "v2-building").one().id

    p = world["client"].get(f"/dataset/{did}/progress", headers=_h(world, "u1")).json()
    assert p["engine"] == "v2" and p["step"] == 2 and p["total_steps"] == 8
    assert p["message"].startswith("Preparing · 0/6 items")
    assert p["progress"] == 0 and p["jobs"]["queued"] > 0

    # No jobs at all while 'processing' → the one state a person must fix.
    with world["S"]() as s:
        s.query(Job).filter(Job.dataset_id == did).delete(synchronize_session=False)
        s.commit()
    p = world["client"].get(f"/dataset/{did}/progress", headers=_h(world, "u1")).json()
    assert p["step"] == 0 and "job worker" in p["message"]

    # Error: the root failure is named.
    with world["S"]() as s:
        s.add(Job(dataset_id=did, kind="embed", key="k-fail", state="failed",
                  error="provider said no", payload={}))
        s.query(Dataset).filter(Dataset.id == did).update({"status": "error"})
        s.commit()
    p = world["client"].get(f"/dataset/{did}/progress", headers=_h(world, "u1")).json()
    assert p["message"] == "Processing failed in embed: provider said no"


# ─────────────────────────────────────────────────────────────────────
# Search bar
# ─────────────────────────────────────────────────────────────────────

def test_search_bar_places_the_query_in_the_layout(world, ds):
    c = world["client"]
    rows = _rows(world, ds)
    bounds = c.get(f"/dataset/slug/{ds['slug']}/data/bounds", headers=_h(world, "u1")).json()
    r = c.get(f"/dataset/{ds['id']}/search?query=rockets+in+orbit", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    xy = r.json()
    assert isinstance(xy, list) and len(xy) == 2 and all(isinstance(v, float) for v in xy)
    # A space query lands nearer the space rows than the kitchen rows.
    space = [row for row in rows if row["title"] in ("Orbit", "Lander", "Probe")]
    kitchen = [row for row in rows if row["title"] not in ("Orbit", "Lander", "Probe")]

    def _dist(a, b):
        return ((a[0] - b["x"]) ** 2 + (a[1] - b["y"]) ** 2) ** 0.5

    assert min(_dist(xy, p) for p in space) < min(_dist(xy, p) for p in kitchen)
    assert bounds["total"] == 6
    # ACL on the new branch.
    assert c.get(f"/dataset/{ds['id']}/search?query=x").status_code == 401
    assert c.get(f"/dataset/{ds['id']}/search?query=x", headers=_h(world, "u2")).status_code == 403


def test_search_bar_knn_fallback_when_the_model_cannot_place(world, ds):
    from shared.database.v2.models import Projection

    with world["S"]() as s:
        proj = (
            s.query(Projection)
            .filter(Projection.dataset_id == ds["id"], Projection.state == "promoted")
            .one()
        )
        original = proj.method
        proj.method = "mystery"
        s.commit()
    try:
        r = world["client"].get(
            f"/dataset/{ds['id']}/search?query=chocolate+cake", headers=_h(world, "u1")
        )
        assert r.status_code == 200, r.text
        xy = r.json()
        assert isinstance(xy, list) and len(xy) == 2
        rows = _rows(world, ds)
        kitchen = [row for row in rows if row["title"] in ("Bread", "Soup", "Cake")]
        space = [row for row in rows if row["title"] not in ("Bread", "Soup", "Cake")]

        def _dist(a, b):
            return ((a[0] - b["x"]) ** 2 + (a[1] - b["y"]) ** 2) ** 0.5

        # The softmax-weighted k-NN average (the legacy rule, k=10 over all
        # six items) leans towards the kitchen rows for a kitchen query.
        assert min(_dist(xy, p) for p in kitchen) < min(_dist(xy, p) for p in space)
    finally:
        with world["S"]() as s:
            s.query(Projection).filter(Projection.id == proj.id).update({"method": original})
            s.commit()


# ─────────────────────────────────────────────────────────────────────
# Clusters: labels + point fields
# ─────────────────────────────────────────────────────────────────────

def test_cluster_labels_and_point_fields_agree(world, ds):
    c = world["client"]
    r = c.get(f"/dataset/{ds['id']}/cluster-labels?method=hdbscan", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    labels = r.json()
    assert len(labels) == 2
    from serving_v2 import V2_ID_OFFSET

    assert {l["clustering_method"] for l in labels} == {"hdbscan"}
    assert {l["hierarchy_level"] for l in labels} == {0}
    assert sorted(l["cluster_id"] for l in labels) == [0, 1]
    assert all(l["id"] >= V2_ID_OFFSET for l in labels)
    assert all(l["label"].startswith("cluster:") for l in labels)
    assert all(l["centroid_x"] is not None for l in labels)
    members = {l["label"]: set(l["member_object_ids"]) for l in labels}
    all_members = set().union(*members.values())
    assert len(all_members) == 6 and all(m >= V2_ID_OFFSET for m in all_members)
    assert {l["member_count"] for l in labels} == {3}

    rows = _rows(world, ds)
    for row in rows:
        assert row["cluster_topic"] in members
        assert row["id"] in members[row["cluster_topic"]]
        assert row["hdbscan_cluster_topic"] == row["cluster_topic"]
        assert row["kmeans_cluster_topic"] == row["cluster_topic"]
        assert isinstance(row["cluster"], int) and row["hdbscan_cluster"] == row["cluster"]
    by_label = {}
    for row in rows:
        by_label.setdefault(row["cluster_topic"], set()).add(row["title"])
    assert {frozenset(v) for v in by_label.values()} == {
        frozenset({"Orbit", "Lander", "Probe"}), frozenset({"Bread", "Soup", "Cake"}),
    }

    # The method is echoed, a reducer scope has nothing to answer, level filters apply.
    assert {l["clustering_method"] for l in c.get(
        f"/dataset/{ds['id']}/cluster-labels?method=kmeans", headers=_h(world, "u1")
    ).json()} == {"kmeans"}
    assert c.get(f"/dataset/{ds['id']}/cluster-labels?reducer_id=9", headers=_h(world, "u1")).json() == []
    assert c.get(f"/dataset/{ds['id']}/cluster-labels?level=3", headers=_h(world, "u1")).json() == []
    assert c.get(f"/dataset/{ds['id']}/cluster-labels").status_code == 401


def test_bounds_overview_carries_cluster_records(world, ds):
    """First-paint placeholders colour like their real points."""
    c = world["client"]
    b = c.get(f"/dataset/slug/{ds['slug']}/data/bounds", headers=_h(world, "u1")).json()
    rows = {row["id"]: row for row in _rows(world, ds)}
    assert len(b["overview"]) == 6 and len(b["overview_clusters"]) == 2
    for wire_id, x, y, ci in b["overview"]:
        record = b["overview_clusters"][ci]
        assert record["cluster_topic"] == rows[wire_id]["cluster_topic"]
        assert record["cluster"] == rows[wire_id]["cluster"]
        assert (x, y) == (rows[wire_id]["x"], rows[wire_id]["y"])
    # Overview order is the /data stream order (unit id), so offset paging pairs with it.
    assert [p[0] for p in b["overview"]] == [row["id"] for row in _rows(world, ds)]


def test_paged_data_keeps_cluster_fields(world, ds):
    c = world["client"]
    page = c.get(f"/dataset/slug/{ds['slug']}/data?limit=2&offset=2", headers=_h(world, "u1")).json()
    assert len(page) == 2 and all(row["cluster_topic"] for row in page)


# ─────────────────────────────────────────────────────────────────────
# Metadata (id route), summarize, embeddings, content
# ─────────────────────────────────────────────────────────────────────

def test_metadata_id_route_matches_slug_route(world, ds):
    c = world["client"]
    by_id = c.get(f"/dataset/{ds['id']}/metadata", headers=_h(world, "u1"))
    by_slug = c.get(f"/dataset/slug/{ds['slug']}/metadata", headers=_h(world, "u1"))
    assert by_id.status_code == 200 and by_slug.status_code == 200
    assert by_id.json() == by_slug.json()
    names = {f["name"] for f in by_id.json()}
    assert "Team" in names
    summary = c.get(f"/dataset/{ds['id']}/metadata?fields=summary", headers=_h(world, "u1")).json()
    team = next(f for f in summary if f["name"] == "Team")
    assert team["is_numeric"] and team["values"] == [] and team["count"] == 6
    assert c.get(f"/dataset/{ds['id']}/metadata").status_code == 401


def test_summarize_reads_chunk_text_by_wire_id(world, ds):
    main = world["main"]
    rows = _rows(world, ds)
    ids = [row["id"] for row in rows if row["title"] in ("Orbit", "Bread")]
    seen = {}

    def _fake_chat(model, messages, **kwargs):
        seen["texts"] = messages[1]["content"]
        return "One sentence."

    original = main.get_chat_completion_response
    main.get_chat_completion_response = _fake_chat
    try:
        r = world["client"].post(
            f"/dataset/{ds['id']}/summarize", json={"ids": ids}, headers=_h(world, "u1")
        )
        assert r.status_code == 200, r.text
        assert "low earth orbit" in seen["texts"] and "sourdough" in seen["texts"]
        r = world["client"].post(
            f"/dataset/{ds['id']}/summarize", json={"ids": [10**12 + 999999]}, headers=_h(world, "u1")
        )
        assert r.status_code == 404
        assert world["client"].post(f"/dataset/{ds['id']}/summarize", json={"ids": ids}).status_code == 401
    finally:
        main.get_chat_completion_response = original


def test_card_snippet_drops_the_leading_title_and_clips(world):
    import serving_v2

    assert serving_v2.card_snippet("Lunch", "Lunch\n\nShall we  meet\nat noon?") == "Shall we meet at noon?"
    assert serving_v2.card_snippet("Lunch", "Running late") == "Running late"
    assert serving_v2.card_snippet("Lunch", "Lunch\n\nLunch\n\nAt noon") == "At noon"
    assert serving_v2.card_snippet(None, None) == ""
    assert len(serving_v2.card_snippet("", "word " * 500)) == serving_v2.ITEM_CARD_SNIPPET_CHARS


def test_item_cards_serve_what_a_card_draws(world, ds):
    """ADR-082 addendum: the map draws a card for the items in view from
    this one small request — title, date, the text's lead and the mail
    metadata a card shows, for the dataset's own active items only."""
    import serving_v2
    from shared.database.v2.models import Item

    rows = _rows(world, ds)
    by_title = {row["title"]: row["id"] for row in rows}
    orbit, bread = by_title["Orbit"], by_title["Bread"]
    with world["S"]() as s:
        item = s.get(Item, serving_v2.from_wire_id(orbit))
        before = item.item_metadata
        item.item_metadata = {**(before or {}), "sender": "Ada", "attachments": 2, "read": "no"}
        s.commit()
    try:
        url = f"/dataset/{ds['id']}/item-cards"
        r = world["client"].post(url, json={"ids": [bread, orbit, 10**12 + 999999, 7]}, headers=_h(world, "u1"))
        assert r.status_code == 200, r.text
        cards = r.json()
        assert [c["id"] for c in cards] == [bread, orbit]  # request order, strangers dropped
        assert cards[0]["title"] == "Bread" and "sourdough" in cards[0]["snippet"]
        assert not cards[0]["snippet"].startswith("Bread")
        assert "sender" not in cards[0]
        assert cards[1]["sender"] == "Ada" and cards[1]["attachments"] == 2 and cards[1]["read"] == "no"
        assert set(cards[1]) <= {"id", "title", "date", "snippet", "sender", "attachments", "read", "flagged"}

        too_many = {"ids": list(range(serving_v2.ITEM_CARD_MAX_IDS + 1))}
        assert world["client"].post(url, json=too_many, headers=_h(world, "u1")).status_code == 422
        assert world["client"].post(url, json={"ids": [orbit]}).status_code == 401
    finally:
        # The dataset is shared by the module: leave its metadata as found.
        with world["S"]() as s:
            s.get(Item, serving_v2.from_wire_id(orbit)).item_metadata = before
            s.commit()


def test_object_embeddings_serve_primary_space_vectors(world, ds):
    rows = _rows(world, ds)
    ids = [row["id"] for row in rows[:3]]
    r = world["client"].get(
        f"/dataset/{ds['id']}/object-embeddings?object_ids={','.join(map(str, ids))}",
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert {b["object_id"] for b in body} == set(ids)
    assert all(len(b["embedding"]) == 3 for b in body)


def test_content_redirects_to_link_or_serves_local_file(world, ds, tmp_path):
    from shared.database.v2.models import Item

    c = world["client"]
    rows = _rows(world, ds)
    orbit = next(row for row in rows if row["title"] == "Orbit")
    r = c.get(f"/dataset/{ds['id']}/content/{orbit['id']}", headers=_h(world, "u1"), follow_redirects=False)
    assert r.status_code in (302, 307), r.text
    assert r.headers["location"] == "https://x/1"

    local = tmp_path / "note.txt"
    local.write_text("hello from disk")
    bread = next(row for row in rows if row["title"] == "Bread")
    with world["S"]() as s:
        s.query(Item).filter(Item.id == bread["id"] - 10**12).update({"link": f"file://{local}"})
        s.commit()
    # On a CSV-backed dataset a file:// link is data, not a path the server
    # opens: refused whatever the file points at.
    r = c.get(f"/dataset/{ds['id']}/content/{bread['id']}", headers=_h(world, "u1"))
    assert r.status_code == 404, r.text
    # A local file source serves a file inside its own tree, and nothing
    # outside it.
    from shared.database.database import Dataset

    with world["S"]() as s:
        before = s.query(Dataset.source_type, Dataset.source_url).filter(Dataset.id == ds["id"]).one()
        s.query(Dataset).filter(Dataset.id == ds["id"]).update(
            {"source_type": "folder", "source_url": str(tmp_path)}
        )
        s.commit()
    try:
        r = c.get(f"/dataset/{ds['id']}/content/{bread['id']}", headers=_h(world, "u1"))
        assert r.status_code == 200 and r.text == "hello from disk"
        outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
        outside.write_text("not this dataset's file")
        with world["S"]() as s:
            s.query(Item).filter(Item.id == bread["id"] - 10**12).update({"link": f"file://{outside}"})
            s.commit()
        assert c.get(f"/dataset/{ds['id']}/content/{bread['id']}", headers=_h(world, "u1")).status_code == 404
    finally:
        with world["S"]() as s:
            s.query(Dataset).filter(Dataset.id == ds["id"]).update(
                {"source_type": before[0], "source_url": before[1]}
            )
            s.commit()
    assert c.get(f"/dataset/{ds['id']}/content/{10**12 + 424242}", headers=_h(world, "u1")).status_code == 404
    assert c.get(f"/dataset/{ds['id']}/content/{orbit['id']}").status_code == 403


# ─────────────────────────────────────────────────────────────────────
# Phase C: the chat agent's current-dataset tools on a v2 dataset
# ─────────────────────────────────────────────────────────────────────

def _tools(world, ds):
    import agentic_qa
    from shared.ai_client.tools import ToolCall

    session = world["S"]()
    specs, dispatch, cited, ui_actions = agentic_qa.build_qa_tools(ds["id"], session)

    def call(name, **args):
        return dispatch(ToolCall(id="c", name=name, input=args)).content

    return session, call, cited, ui_actions


def test_agent_document_tools_read_v2_items(world, ds):
    session, call, cited, _ = _tools(world, ds)
    try:
        listing = call("list_documents")
        assert listing.startswith("6 documents total; showing 6")
        assert "Orbit" in listing and "id 1000000" in listing
        from serving_v2 import V2_ID_OFFSET

        assert all(i >= V2_ID_OFFSET for i in cited) and len(cited) == 6

        hits = call("search_documents", query="rockets in orbit", k=3)
        assert hits.startswith("3 documents") and "sim " in hits
        first = hits.splitlines()[1]
        assert any(t in first for t in ("Orbit", "Lander", "Probe"))
        # Snippets are the description text, not the title chunk repeated.
        assert any(s in hits for s in ("low earth orbit", "landing on the moon", "Deep space probes"))
        assert "  Orbit\n" not in hits

        wire_id = int(first.split("|")[0].split()[1])
        doc = call("read_document", id=wire_id)
        assert doc.startswith("# ") and f"(id {wire_id})" in doc
        by_title = call("read_document", title="Bread")
        assert "sourdough" in by_title and by_title.startswith("# Bread (id ")
        assert "\n\nBread\n\n" not in by_title  # title chunk not repeated as body
        assert call("read_document", id=V2_ID_OFFSET + 99999999) == f"No document with id {V2_ID_OFFSET + 99999999}."

        kw = call("keyword_search", query="kitchen")
        assert kw.startswith("3 documents contain 'kitchen'")
        assert call("keyword_search", query="zebra") == "No documents contain 'zebra'."

        assert call("count_documents") == (
            "6 distinct documents in the collection (chunks grouped by their source document)."
        )
        counted = call("count_documents", field="Team", value="4")
        assert counted.startswith("2 distinct documents have Team = '4'")
        assert "Unknown field 'Nope'" in call("count_documents", field="Nope", value="1")
        assert "Provide a `value`" in call("count_documents", field="Team")

        values = call("search_field_values", field="Team", query="")
        assert "Top stored values of 'Team' (4 distinct)" in values
        assert "'4' | 2 documents (2 chunks)" in values

        ranked = call("rank_documents_by_field", field="Team", order="desc", limit=2)
        assert ranked.startswith("Top 2 by Team (largest first)")
        assert "Lander" in ranked.splitlines()[1] and "Team=7" in ranked
        assert call("rank_documents_by_field", field="date") == "Error: this dataset has no dates to rank by."
    finally:
        session.close()


def test_agent_map_tools_read_v2_clusters(world, ds):
    import json as _json

    session, call, cited, ui_actions = _tools(world, ds)
    try:
        caps = _json.loads(call("get_ui_capabilities"))
        assert caps["engine"] == "v2" and caps["has_dates"] is False
        assert caps["timeline_mode"] == "id" and caps["date_range"]["min"] >= 10**12
        # The CSV door keeps structural columns (Link) in item.metadata beside
        # the unmapped ones (Team) — the same list the Metadata Filters show.
        fields = {f["name"]: f for f in caps["metadata_fields"]}
        assert set(fields) == {"Link", "Team"}
        assert fields["Team"]["type"] == "numeric" and fields["Team"]["max"] == 7.0
        assert fields["Link"]["type"] == "categorical"
        assert caps["cluster_methods"] == ["kmeans", "hdbscan"]
        assert len(caps["topics"]) == 2 and {t["cluster_id"] for t in caps["topics"]} == {0, 1}
        assert caps["embedding_model"] == "fake-embed-model"
        assert caps["semantic_axes_supported"] is True

        desc = _json.loads(call("describe_map"))
        assert desc["region_count"] == 2 and desc["item_count"] == 6
        labels = {r["label"] for r in desc["regions"]}
        assert all(l.startswith("cluster:") for l in labels)

        found = _json.loads(call("find_topics", query="Bread"))
        assert found["match_count"] == 1
        match = found["matches"][0]
        assert match["document_count"] == 3 and match["chunk_count"] == 3
        assert match["location"] == "a top-level region of the map itself"

        ok = call("highlight_topic", cluster_id=match["cluster_id"])
        assert ok.startswith("ok: highlighted") and "(3 points" in ok
        action = ui_actions[-1]
        assert action["type"] == "highlight_topic" and len(action["object_ids"]) == 3
        assert all(i >= 10**12 for i in action["object_ids"])
        assert "no cluster with id 42" in call("highlight_topic", cluster_id=42)

        rows = _rows(world, ds)
        orbit = next(r for r in rows if r["title"] == "Orbit")
        assert call("focus_object", id=orbit["id"]) == (
            f"ok: flying to 'Orbit' (id {orbit['id']}) and opening its panel."
        )
        assert "no document with id" in call("focus_object", id=10**12 + 777777)

        filt = call("apply_metadata_filter", field="Team", min=4)
        assert filt.startswith("ok") or "Filtered" in filt or filt
        assert ui_actions[-1]["type"] == "set_metadata_filter"
        assert ui_actions[-1]["min"] == 4.0 and ui_actions[-1]["data_max"] == 7.0
    finally:
        session.close()


def test_agent_turn_resolves_v2_citations_and_topic_refs(world, ds, monkeypatch):
    """A full turn with the model replaced: the scripted answer cites a v2
    item it retrieved and a topic; both resolve to titles / members, and the
    highlight set is the cited item itself (an item is a document)."""
    import agentic_qa
    from shared.ai_client.agent import AgentResult
    from shared.ai_client.tools import ToolCall

    class _Provider:
        provider_name = "fake"

        def supports_tool_use(self):
            return True

    monkeypatch.setattr(agentic_qa, "get_chat_client", lambda: _Provider())
    monkeypatch.setattr(agentic_qa, "get_chat_model", lambda: "fake-chat")
    captured = {}

    def _fake_loop(provider, model, system_prompt, messages, specs, dispatch, **kwargs):
        out = dispatch(ToolCall(id="1", name="search_documents", input={"query": "cake", "k": 1})).content
        wire_id = int(out.splitlines()[1].split("|")[0].split()[1])
        captured["wire_id"] = wire_id
        return AgentResult(answer=f"Baking lives in [[id:{wire_id}]] within [[topic:1]] and [[id:5]].")

    monkeypatch.setattr(agentic_qa, "run_agent_loop", _fake_loop)
    session = world["S"]()
    try:
        result, citations, topic_refs, ui_actions, highlight_ids, model_id = agentic_qa.run_agentic_qa(
            ds["id"], "where is baking?", [], session
        )
    finally:
        session.close()
    assert model_id == "fake-chat"
    assert result.answer == "Baking lives in [1] within [[T:1]] and ."
    assert len(citations) == 1 and citations[0]["object_id"] == captured["wire_id"]
    assert citations[0]["title"] in ("Bread", "Soup", "Cake")
    assert citations[0]["link"].startswith("https://x/")
    assert len(topic_refs) == 1 and topic_refs[0]["cluster_id"] == 1
    assert len(topic_refs[0]["object_ids"]) == 3
    assert highlight_ids == [captured["wire_id"]]


# ─────────────────────────────────────────────────────────────────────
# Phase D: /append on a v2 dataset
# ─────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────
# Media lane (ADR-080): an image-only row is a point and a search hit
# ─────────────────────────────────────────────────────────────────────

IMAGE_SEARCH_CSV = (
    "Title,Description,Image,Link\n"
    "Orbit,Satellites and rockets in low earth orbit around the planet,,https://y/1\n"
    "Bread,Baking sourdough bread in a home kitchen oven every weekend,,https://y/2\n"
    "Soup,Simmering vegetable soup and stock in the kitchen all afternoon,,https://y/3\n"
    ",,https://img.example/rocket-launch-into-orbit.png,https://y/4\n"
)


def test_text_query_ranks_an_image_item_in_v2_search(world, mp, monkeypatch):
    """The CSV door's image column is embedded through the media lane
    (native lane stubbed; the fake image embedder scores the picture's
    file name with the same vocabulary as the fake text embedder, so the
    photo of a rocket launch lands with the space rows): the image-only
    row — no title, no description — gets an item vector, a point in the
    layout and ranks above the kitchen rows for a text query."""
    from shared.analysis import topics_top_down
    from shared.database.database import Dataset
    from shared.database.v2.models import EmbeddingSpace, ItemEmbedding
    from shared.ingest import drain_queue_sync, steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    mp.setattr(topics_top_down, "_llm_label_cluster", _fake_label)
    monkeypatch.setattr(
        steps, "_space_capabilities",
        lambda space, settings: {"images": "native", "vision_provider": None, "chat_provider": None,
                                 "chat_model": None, "method": "vision", "reason": "stub"},
    )
    fetched = []

    def _fetch(ref):
        fetched.append(ref)
        return ref.encode(), "image/png"

    monkeypatch.setattr(steps, "_fetch_media", _fetch)
    monkeypatch.setattr(
        steps, "_embed_images",
        lambda space, caps, images: [
            _fake_embed(space, [img[0].decode().rsplit("/", 1)[-1].replace("-", " ")])[0] for img in images
        ],
    )
    body = {
        "name": "v2 image search", "slug": "v2-image-search", "description": "d", "public": False,
        "topics": [], "csv_string": IMAGE_SEARCH_CSV,
        "field_map": {"title": "Title", "text": "Description", "image": "Image", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    drain_queue_sync(world["S"])
    assert fetched == ["https://img.example/rocket-launch-into-orbit.png"]

    with world["S"]() as s:
        row = s.query(Dataset).filter(Dataset.slug == "v2-image-search").one()
        assert row.status == "complete", row.status
        space = s.query(EmbeddingSpace).filter(EmbeddingSpace.dataset_id == row.id).one()
        assert "image" in (space.modality_coverage or [])
        assert s.query(ItemEmbedding).filter(ItemEmbedding.space_id == space.id).count() == 4

    rows = world["client"].get("/dataset/slug/v2-image-search/data", headers=_h(world, "u1")).json()
    assert len(rows) == 4  # the image-only row is a point
    image_row = next(p for p in rows if not p.get("title"))
    assert image_row["x"] is not None and image_row["y"] is not None

    r = world["client"].get(f"/v2/dataset/{row.id}/search?query=rockets+in+orbit&k=4", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    ranked = [res["link"] for res in results]
    assert ranked.index("https://y/4") < ranked.index("https://y/2")
    assert ranked.index("https://y/4") < ranked.index("https://y/3")
    assert {ranked[0], ranked[1]} == {"https://y/1", "https://y/4"}
    hit = next(res for res in results if res["link"] == "https://y/4")
    assert hit["id"] == image_row["id"] and hit["x"] == image_row["x"]


def test_append_adds_rows_through_the_diff_engine(world, ds, mp):
    """Canonical-keyed items (the legacy door's contract) land as new items,
    get placed in the promoted layout and clustered; re-appending the same
    rows is a content-hash no-op; the dataset ends complete again."""
    from shared.database.database import Dataset
    from shared.ingest import drain_queue_sync, steps
    from shared.analysis import topics_top_down

    mp.setattr(steps, "_embed_texts", _fake_embed)
    mp.setattr(topics_top_down, "_llm_label_cluster", _fake_label)
    c = world["client"]
    items = [
        {"title": "Comet", "text": "Comets and asteroids on long orbits beyond mars", "link": "https://x/7", "Team": "9"},
        {"title": "Pie", "text": "Baking an apple pie in the kitchen oven", "link": "https://x/8", "Team": "1"},
    ]
    assert c.post(f"/dataset/{ds['id']}/append", json={"items": items}).status_code == 401
    assert c.post(f"/dataset/{ds['id']}/append", json={"items": items}, headers=_h(world, "u2")).status_code == 403
    r = c.post(f"/dataset/{ds['id']}/append", json={"items": items}, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["engine"] == "v2" and body["appended"] == 2 and body["modified"] == 0
    with world["S"]() as s:
        assert s.get(Dataset, ds["id"]).status == "updating"
    drain_queue_sync(world["S"])
    with world["S"]() as s:
        assert s.get(Dataset, ds["id"]).status == "complete"

    rows = _rows(world, ds)
    assert len(rows) == 8
    comet = next(row for row in rows if row["title"] == "Comet")
    assert comet["cluster_topic"] and isinstance(comet["x"], float)
    # The appended row's extra key is a metadata value like the originals'.
    meta = c.get(f"/dataset/{ds['id']}/metadata?field=Team", headers=_h(world, "u1")).json()
    team = next(f for f in meta if f["name"] == "Team")
    assert {v["object_id"]: v["value"] for v in team["values"]}[comet["id"]] == 9.0
    # Home tile count follows.
    listed = next(d for d in c.get("/dataset", headers=_h(world, "u1")).json() if d["id"] == ds["id"])
    assert listed["num_objects"] == 8

    # Same rows again: identity by link → nothing new.
    r = c.post(f"/dataset/{ds['id']}/append", json={"items": items}, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    assert r.json()["appended"] == 0 and r.json()["unchanged"] == 2
    drain_queue_sync(world["S"])
    assert len(_rows(world, ds)) == 8

    # Contract errors.
    assert c.post(f"/dataset/{ds['id']}/append", json={"items": []}, headers=_h(world, "u1")).status_code == 400
    assert c.post(f"/dataset/{ds['id']}/append", json={"items": ["x"]}, headers=_h(world, "u1")).status_code == 422  # pydantic: items must be objects
    r = c.post(f"/dataset/{ds['id']}/append", json={"items": [{"Team": "3"}]}, headers=_h(world, "u1"))
    assert r.status_code == 400 and "content column" in r.json()["detail"]


# ─────────────────────────────────────────────────────────────────────
# Phase E: thumbnails / atlases for v2 image chunks
# ─────────────────────────────────────────────────────────────────────

class _FakeImage:
    def __init__(self, url):
        self.url = url
        self.size = (900, 600)

    def thumbnail(self, box):
        self.size = box


class _FakeToolkit:
    """Stands in for processing_server/utils/thumbnail.py: records what the
    step asks of it and keeps an in-memory 'storage' of thumbnail keys."""

    def __init__(self, fail_urls=()):
        self.stored = {}
        self.downloads = []
        self.atlas_calls = []
        self.fail_urls = set(fail_urls)

    def get_thumbnails_in_storage(self, slug):
        return [k for k in self.stored if k.startswith(f"thumbnails/{slug}/")]

    def download_and_validate_image(self, url):
        self.downloads.append(url)
        if url in self.fail_urls:
            return None
        return _FakeImage(url)

    def upload_thumbnail_to_storage(self, img, object_id, slug, file_type):
        key = f"thumbnails/{slug}/{object_id}.png"
        self.stored[key] = img
        return key

    def load_image_from_storage(self, key):
        return self.stored.get(key)

    def generate_texture_atlas_from_images(self, slug, tiles):
        self.atlas_calls.append([name for _, name in tiles])
        return ([f"thumbnails/{slug}/atlas_0.png"], f"thumbnails/{slug}/atlas_metadata.json")


IMAGE_CSV = (
    "Title,Description,Image,Link\n"
    "Pic A,A photo of a red bicycle leaning on a wall,https://img.example/a.png,https://x/a\n"
    "Pic B,A photo of a blue boat on a lake,https://img.example/b.png,https://x/b\n"
    "No Pic,A row without any image at all,,https://x/c\n"
    "Broken,A row whose image host is down,https://img.example/broken.png,https://x/d\n"
)


def test_thumbnails_job_builds_wire_id_tiles_and_atlas(world, mp, monkeypatch):
    from shared.analysis import thumbnails as thumbs_mod
    from shared.database.database import Dataset
    from shared.database.v2.models import Job
    from shared.ingest import drain_queue_sync, steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    toolkit = _FakeToolkit(fail_urls={"https://img.example/broken.png"})
    monkeypatch.setattr(thumbs_mod, "_backend", lambda: toolkit)

    body = {
        "name": "v2 pics", "slug": "v2-pics", "description": "d", "public": False,
        "topics": [], "csv_string": IMAGE_CSV,
        "field_map": {"title": "Title", "text": "Description", "image": "Image", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    mp.setattr(__import__("shared.analysis.topics_top_down", fromlist=["x"]), "_llm_label_cluster", _fake_label)
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    drain_queue_sync(world["S"])

    with world["S"]() as s:
        ds_row = s.query(Dataset).filter(Dataset.slug == "v2-pics").one()
        assert ds_row.status == "complete"
        job = (
            s.query(Job)
            .filter(Job.dataset_id == ds_row.id, Job.kind == "thumbnails_v2")
            .order_by(Job.id.desc())
            .first()
        )
        assert job is not None and job.state == "done", (job and job.error)
        assert job.result["downloaded"] == 2 and job.result["failed"] == 1
        assert job.result["thumbnails"] == 2 and job.result["atlases"] == 1
        assert job.result["metadata_key"] == "thumbnails/v2-pics/atlas_metadata.json"

    rows = world["client"].get("/dataset/slug/v2-pics/data", headers=_h(world, "u1")).json()
    by_title = {row["title"]: row["id"] for row in rows}
    # Tiles are keyed by WIRE id — the id the map holds and the client asks for.
    assert set(toolkit.stored) == {
        f"thumbnails/v2-pics/{by_title['Pic A']}.png",
        f"thumbnails/v2-pics/{by_title['Pic B']}.png",
    }
    assert toolkit.atlas_calls == [[f"{by_title['Pic A']}.png", f"{by_title['Pic B']}.png"]]
    assert sorted(toolkit.downloads) == sorted([
        "https://img.example/a.png", "https://img.example/b.png", "https://img.example/broken.png",
    ])

    # Incremental: an append with one more image downloads only that one and
    # repacks the atlas from all stored tiles.
    r = world["client"].post(
        f"/dataset/{ds_row.id}/append",
        json={"items": [{"title": "Pic C", "text": "A photo of a green tent in a field", "image": "https://img.example/c.png", "link": "https://x/e"}]},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    toolkit.downloads.clear()
    drain_queue_sync(world["S"])
    # Only the new image and the one that failed last time are fetched;
    # stored tiles are never re-downloaded.
    assert sorted(toolkit.downloads) == ["https://img.example/broken.png", "https://img.example/c.png"]
    assert len(toolkit.stored) == 3 and len(toolkit.atlas_calls[-1]) == 3

    # The detail payload still points at the source image (no atlas needed
    # to show a picture) and the atlas endpoint answers (empty storage here).
    detail = world["client"].get(f"/object/{by_title['Pic A']}", headers=_h(world, "u1")).json()
    assert detail["image"] == "https://img.example/a.png"
    assert world["client"].get("/dataset/v2-pics/atlas", headers=_h(world, "u1")).status_code == 200


def test_thumbnails_job_is_a_noop_without_images_and_never_fails(world, ds, monkeypatch):
    from shared.analysis import thumbnails as thumbs_mod

    with world["S"]() as s:
        # Text-only dataset: skipped before any toolkit call.
        monkeypatch.setattr(thumbs_mod, "_backend", lambda: _FakeToolkit())
        out = thumbs_mod.thumbnails_v2(s, {"dataset_id": ds["id"], "dataset_slug": ds["slug"]})
        assert out["skipped"] == "no image chunks"
        # No toolkit (app server, unit harness): skipped, never raised.
        monkeypatch.setattr(thumbs_mod, "_backend", lambda: None)
        out = thumbs_mod.thumbnails_v2(s, {"dataset_id": ds["id"], "dataset_slug": ds["slug"]})
        assert out["skipped"].startswith("thumbnail toolkit unavailable")

        class _Broken:
            def get_thumbnails_in_storage(self, slug):
                raise RuntimeError("storage down")

        monkeypatch.setattr(thumbs_mod, "_backend", lambda: _Broken())
        monkeypatch.setattr(thumbs_mod, "_image_items", lambda session, did: [(1, "https://img.example/x.png")])
        out = thumbs_mod.thumbnails_v2(s, {"dataset_id": ds["id"], "dataset_slug": ds["slug"]})
        assert out["error"] == "storage down" and out["thumbnails"] == 0



def test_atlas_reports_pending_while_the_thumbnail_job_runs(world, ds):
    """``GET /dataset/{slug}/atlas`` says ``pending`` while a ``thumbnails_v2``
    job for the dataset is queued or running (the step runs AFTER the row is
    complete, so the map polls instead of fetching once and showing nothing),
    and never for a legacy dataset."""
    from shared.database import DatasetTable
    from shared.database.v2.models import Job
    from shared.jobs import enqueue

    def atlas(slug):
        r = world["client"].get(f"/dataset/{slug}/atlas", headers=_h(world, "u1"))
        assert r.status_code == 200, r.text
        return r.json()

    body = atlas(ds["slug"])
    assert body["atlases"] == [] and body["pending"] is False and body["tiles"] == 0

    with world["S"]() as s:
        job = enqueue(
            s,
            "thumbnails_v2",
            dataset_id=ds["id"],
            payload={"dataset_id": ds["id"], "dataset_slug": ds["slug"]},
            key_inputs={"dataset_id": ds["id"], "kind": "thumbnails_v2", "probe": "pending"},
            weight_class="io",
            force=True,
        )
        s.commit()
        job_id = job.id
    try:
        assert atlas(ds["slug"])["pending"] is True
        with world["S"]() as s:
            s.query(Job).filter(Job.id == job_id).update({"state": "running"})
            s.commit()
        assert atlas(ds["slug"])["pending"] is True
    finally:
        with world["S"]() as s:
            s.query(Job).filter(Job.id == job_id).update({"state": "done"})
            s.commit()
    assert atlas(ds["slug"])["pending"] is False

    # A legacy dataset builds its tiles before completion: never pending.
    with world["S"]() as s:
        legacy = DatasetTable().create_record(
            s,
            name="legacy atlas probe",
            slug="legacy-atlas-probe",
            description="",
            owner_id=str(world["u1"]["id"]),
            owner_email=world["u1"]["email"],
            public=False,
            data_type="csv",
            settings={},
            status="complete",
        )
        s.commit()
        legacy_slug = legacy.slug
    body = atlas(legacy_slug)
    assert body["pending"] is False and body["atlases"] == [] and body["tiles"] == 0


# ─────────────────────────────────────────────────────────────────────
# Phase G: the owner's timeline field resolves against v2 item metadata
# ─────────────────────────────────────────────────────────────────────

def test_timeline_field_resolves_against_v2_metadata(world, ds):
    import json as _json

    import timeline_field
    from shared.database.database import Dataset

    with world["S"]() as s:
        resolved = timeline_field.resolve_timeline_capabilities(s, ds["id"], "Team")
        assert resolved is not None
        assert resolved["field"] == "Team" and resolved["mode"] == "numeric"
        assert resolved["kind"] == "number" and resolved["min"] == 1.0 and resolved["max"] == 9.0
        assert timeline_field.resolve_timeline_capabilities(s, ds["id"], "Nope") is None
        # Owner maps the slider to it (what PATCH /dataset/{id}/settings stores).
        row = s.get(Dataset, ds["id"])
        row.settings = {**(row.settings or {}), "timeline_field": "Team"}
        s.commit()
    try:
        session, call, _, _ = _tools(world, ds)
        try:
            caps = _json.loads(call("get_ui_capabilities"))
        finally:
            session.close()
        assert caps["timeline_field"] == "Team" and caps["timeline_field_kind"] == "number"
        assert caps["timeline_mode"] == "numeric" and caps["autoplay_supported"] is True
        assert caps["date_range"] == {"min": 1, "max": 9}
    finally:
        with world["S"]() as s:
            row = s.get(Dataset, ds["id"])
            settings = dict(row.settings or {})
            settings.pop("timeline_field", None)
            row.settings = settings
            s.commit()


# ─────────────────────────────────────────────────────────────────────
# Phases H–J: Organized Grid, semantic axes / timeseries, overlays
# ─────────────────────────────────────────────────────────────────────

def test_grid_topic_assignment_from_membership(world, ds):
    c = world["client"]
    rows = _rows(world, ds)
    labels = sorted({row["cluster_topic"] for row in rows})
    body = {
        "dataset_ids": [ds["id"]], "target_dataset_id": ds["id"], "branching_factor": 8,
        "leaves_depth": 2, "removed_topics": [], "added_topics": {},
    }
    r = c.post(f"/dataset/{ds['id']}/grid-topic-assignment", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    assignment, hierarchy = r.json()
    assert hierarchy == {labels[0]: {}, labels[1]: {}} or hierarchy == {labels[1]: {}, labels[0]: {}}
    assert sorted(assignment) == labels
    assert sorted(sum(assignment.values(), [])) == sorted(row["id"] for row in rows)
    for row in rows:
        assert row["id"] in assignment[row["cluster_topic"]]

    # Removing a topic folds its items into the nearest remaining leaf;
    # a user-added topic appears in the tree but collects nothing.
    body["removed_topics"] = [labels[0]]
    body["added_topics"] = {"my own topic": {}}
    assignment, hierarchy = c.post(
        f"/dataset/{ds['id']}/grid-topic-assignment", json=body, headers=_h(world, "u1")
    ).json()
    assert set(hierarchy) == {labels[1], "my own topic"}
    assert list(assignment) == [labels[1]] and len(assignment[labels[1]]) == len(rows)
    assert c.post(f"/dataset/{ds['id']}/grid-topic-assignment", json=body).status_code == 401


def test_semantic_axes_and_timeseries(world, ds):
    import datetime as _dt

    from shared.database.v2.models import Item

    c = world["client"]
    rows = _rows(world, ds)
    r = c.post(
        f"/manipulate/{ds['id']}?word_for_x_axis=rocket&word_for_y_axis=kitchen",
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    axes = {row["object_id"]: row for row in r.json()}
    assert set(axes) == {row["id"] for row in rows}
    orbit = next(row for row in rows if row["title"] == "Orbit")
    bread = next(row for row in rows if row["title"] == "Bread")
    assert axes[orbit["id"]]["x"] > axes[bread["id"]]["x"]
    assert axes[bread["id"]]["y"] < axes[orbit["id"]]["y"]  # y is negated similarity
    only_x = c.post(f"/manipulate/{ds['id']}?word_for_x_axis=rocket", headers=_h(world, "u1")).json()
    assert all(abs(row["y"] + row["x"]) < 1e-9 for row in only_x)
    assert c.post(f"/manipulate/{ds['id']}", headers=_h(world, "u1")).status_code == 400
    assert c.post(f"/manipulate/{ds['id']}?word_for_x_axis=rocket").status_code == 401

    # Timeseries needs dates: none yet → []; date two items → two points.
    assert c.get(f"/timeseries/{ds['id']}?y_axis=rocket", headers=_h(world, "u1")).json() == []
    assert c.get(f"/timeseries/{ds['id']}?y_axis=rocket&time_window=weeks", headers=_h(world, "u1")).status_code == 400
    with world["S"]() as s:
        s.query(Item).filter(Item.id == orbit["id"] - 10**12).update({"event_date": _dt.datetime(2020, 3, 1)})
        s.query(Item).filter(Item.id == bread["id"] - 10**12).update({"event_date": _dt.datetime(2021, 7, 1)})
        s.commit()
    try:
        years = c.get(f"/timeseries/{ds['id']}?y_axis=rocket&time_window=years", headers=_h(world, "u1")).json()
        by_id = {row["object_id"]: row for row in years}
        assert set(by_id) == {orbit["id"], bread["id"]}
        assert by_id[orbit["id"]]["x"] == "2020" and by_id[bread["id"]]["x"] == "2021"
        assert by_id[orbit["id"]]["y"] < by_id[bread["id"]]["y"]  # more rocket → lower (negated)
        assert by_id[orbit["id"]]["dataset_id"] == ds["id"]
        months = c.get(f"/timeseries/{ds['id']}?y_axis=rocket&time_window=months", headers=_h(world, "u1")).json()
        assert {row["x"] for row in months} == {2020 + 2 / 12, 2021 + 6 / 12}
    finally:
        with world["S"]() as s:
            s.query(Item).filter(Item.id.in_([orbit["id"] - 10**12, bread["id"] - 10**12])).update(
                {"event_date": None}, synchronize_session=False
            )
            s.commit()


def test_overlays_are_placed_with_the_base_layout(world, ds, mp):
    """A second v2 dataset in the same frozen space, and a legacy dataset
    with same-dims embeddings, overlay onto the base map; a legacy dataset
    from another model is skipped loudly; ACL applies to the overlay."""
    from shared.analysis import topics_top_down
    from shared.database.database import Dataset, Object
    from shared.ingest import drain_queue_sync, steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    mp.setattr(topics_top_down, "_llm_label_cluster", _fake_label)
    c = world["client"]
    body = {
        "name": "v2 overlay", "slug": "v2-overlay", "description": "d", "public": False,
        "topics": [], "csv_string": CSV,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    assert c.post("/upload/sheet", json=body, headers=_h(world, "u1")).status_code == 200
    drain_queue_sync(world["S"])
    with world["S"]() as s:
        overlay_id = s.query(Dataset.id).filter(Dataset.slug == "v2-overlay").scalar()
        legacy = Dataset(
            name="legacy-overlay", slug="legacy-overlay", description="d",
            owner_id=str(world["u1"]["id"]), owner_email=world["u1"]["email"], public=False,
            data_type="csv", status="complete", settings={"embedding_model": "fake-embed-model"},
        )
        other_model = Dataset(
            name="other-model", slug="other-model", description="d",
            owner_id=str(world["u1"]["id"]), owner_email=world["u1"]["email"], public=False,
            data_type="csv", status="complete", settings={"embedding_model": "some-other-model"},
        )
        s.add_all([legacy, other_model])
        s.flush()
        s.add_all([
            Object(dataset_id=legacy.id, title="Legacy rocket", text="rockets", embedding=[3.0, 0.0, 0.1]),
            Object(dataset_id=legacy.id, title="Legacy bread", text="bread", embedding=[0.0, 3.0, 0.2]),
            Object(dataset_id=other_model.id, title="Other", text="x", embedding=[1.0, 1.0, 1.0]),
        ])
        s.commit()
        legacy_id, other_id = legacy.id, other_model.id

    base_rows = _rows(world, ds)
    r = c.get(f"/dataset/{ds['id']}/data?addl={overlay_id}&addl={legacy_id}&addl={other_id}", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    rows = r.json()
    by_dataset = {}
    for row in rows:
        by_dataset.setdefault(row["dataset_id"], []).append(row)
    assert len(by_dataset[ds["id"]]) == len(base_rows)
    assert len(by_dataset[overlay_id]) == 6 and len(by_dataset[legacy_id]) == 2
    assert other_id not in by_dataset  # another model: skipped, never mis-plotted
    v2_overlay = by_dataset[overlay_id]
    assert all(row["id"] >= 10**12 and row["cluster_topic"] for row in v2_overlay)
    legacy_rows = {row["title"]: row for row in by_dataset[legacy_id]}
    assert all(row["id"] < 10**12 for row in legacy_rows.values())
    # Same text, same space → the overlay's rocket row lands on the base's space cluster.
    space_pts = [row for row in base_rows if row["title"] in ("Orbit", "Lander", "Probe", "Comet")]
    kitchen_pts = [row for row in base_rows if row["title"] not in ("Orbit", "Lander", "Probe", "Comet")]

    def _dist(a, b):
        return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5

    lr = legacy_rows["Legacy rocket"]
    assert min(_dist(lr, p) for p in space_pts) < min(_dist(lr, p) for p in kitchen_pts)
    # A private overlay the caller cannot read is refused.
    assert c.get(f"/dataset/{ds['id']}/data?addl={overlay_id}", headers=_h(world, "u2")).status_code in (401, 403)


# ─────────────────────────────────────────────────────────────────────
# Phases L–O: a v2 overlay on a LEGACY base, the Convergence Lens across
# engines, synthetic ideas and concept projections on v2.
# ─────────────────────────────────────────────────────────────────────


class _FakeLegacyReducer:
    """Picklable stand-in for a legacy UMAP model over the fake 3-d space:
    x = 10·space words, y = 10·kitchen words (so a rocket text lands far
    from a bread text); refuses any other dimensionality like UMAP would."""

    def transform(self, vectors):
        import numpy as np

        arr = np.asarray(vectors, dtype=float)
        if arr.ndim != 2 or arr.shape[1] != 3:
            raise ValueError("dims mismatch")
        return np.stack([arr[:, 0] * 10.0, arr[:, 1] * 10.0], axis=1)


@pytest.fixture(scope="module")
def blobs(mp):
    """In-memory object storage (reducer pickles, convergence artifacts)."""
    from shared.storage import operations as ops

    store: dict = {}
    mp.setattr(ops, "file_exists", lambda name: name in store)
    mp.setattr(ops, "get_file", lambda name: store.get(name))

    def _upload(content, name, content_type=None, metadata=None, folder_path=None):
        store[name] = content.encode() if isinstance(content, str) else content
        return True

    mp.setattr(ops, "upload_file", _upload)
    return store


LEGACY_ROWS = [
    ("Legacy rocket", "rockets and satellites in orbit around the planet"),
    ("Legacy moon", "moon rocket engines and mars probes in space"),
    ("Legacy bread", "baking bread in the kitchen oven"),
    ("Legacy soup", "kitchen soup and stock simmering"),
]


def _make_legacy_dataset(world, blobs, slug, model_name="fake-embed-model"):
    """A complete LEGACY dataset in the fake embedding space: objects, a
    primary reducer whose model is pickled in storage, and reduced objects
    laid out by that model."""
    import pickle

    from shared.database.database import Dataset, Object, Reducer, ReducedObject

    model = _FakeLegacyReducer()
    with world["S"]() as s:
        ds_row = Dataset(
            name=slug, slug=slug, description="legacy projects",
            owner_id=str(world["u1"]["id"]), owner_email=world["u1"]["email"], public=False,
            data_type="csv", status="complete", settings={"embedding_model": model_name},
        )
        s.add(ds_row)
        s.flush()
        reducer = Reducer(datasets=[ds_row])
        s.add(reducer)
        s.flush()
        for title, text in LEGACY_ROWS:
            emb = _fake_embed(None, [text])[0]
            obj = Object(dataset_id=ds_row.id, title=title, text=text, embedding=emb)
            s.add(obj)
            s.flush()
            x, y = model.transform([emb])[0]
            s.add(ReducedObject(
                x=float(x), y=float(y), title=title, group=None, date=None,
                reducer_id=reducer.id, object_id=obj.id, dataset_id=ds_row.id,
                cluster_topic=None, kmeans_cluster=None, hdbscan_cluster=None,
                sisters=None, sister_points=[], centroid_point=None,
            ))
        s.commit()
        blobs[f"reducers/reducer_{reducer.id}.pkl"] = pickle.dumps(model)
        return {"id": ds_row.id, "slug": slug, "reducer_id": reducer.id}


@pytest.fixture(scope="module")
def legacy(world, blobs):
    return _make_legacy_dataset(world, blobs, "legacy-base")


def _upload_v2(world, mp, slug, csv=CSV):
    from shared.analysis import topics_top_down
    from shared.database.database import Dataset
    from shared.ingest import drain_queue_sync, steps

    mp.setattr(steps, "_embed_texts", _fake_embed)
    mp.setattr(topics_top_down, "_llm_label_cluster", _fake_label)
    body = {
        "name": slug, "slug": slug, "description": "projects", "public": False,
        "topics": [], "csv_string": csv,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        "settings": {"engine": "v2", "topic_mode": "top_down"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    drain_queue_sync(world["S"])
    with world["S"]() as s:
        row = s.query(Dataset).filter(Dataset.slug == slug).one()
        assert row.status == "complete", row.status
        return row.id


def _dist(a, b):
    return ((a["x"] - b["x"]) ** 2 + (a["y"] - b["y"]) ** 2) ** 0.5


def test_v2_overlay_on_a_legacy_base(world, ds, legacy, mp):
    """Phase L: a v2 dataset overlays a LEGACY map — its item vectors go
    through the base's reducer model; rows carry wire ids, the overlay's
    dataset id, its cluster fields and the base reducer id, on both /data
    routes; another embedding model is skipped loudly; ACL applies."""
    from shared.database.database import Dataset

    c = world["client"]
    for url in (
        f"/dataset/{legacy['id']}/data?addl={ds['id']}",
        f"/dataset/slug/{legacy['slug']}/data?addl={ds['id']}",
    ):
        r = c.get(url, headers=_h(world, "u1"))
        assert r.status_code == 200, r.text
        rows = r.json()
        base = [row for row in rows if row["dataset_id"] == legacy["id"]]
        over = [row for row in rows if row["dataset_id"] == ds["id"]]
        assert len(base) == len(LEGACY_ROWS) and len(over) == len(_rows(world, ds))
        assert all(row["id"] >= 10**12 and row["object_id"] == row["id"] for row in over)
        assert all(row["reducer_id"] == legacy["reducer_id"] and row["cluster_topic"] for row in over)
        orbit = next(row for row in over if row["title"] == "Orbit")
        bread = next(row for row in over if row["title"] == "Bread")
        legacy_rocket = next(row for row in base if row["title"] == "Legacy rocket")
        legacy_bread = next(row for row in base if row["title"] == "Legacy bread")
        assert _dist(orbit, legacy_rocket) < _dist(orbit, legacy_bread)
        assert _dist(bread, legacy_bread) < _dist(bread, legacy_rocket)
    # Pagination on the slug route counts the overlay rows too.
    page = c.get(
        f"/dataset/slug/{legacy['slug']}/data?addl={ds['id']}&offset={len(LEGACY_ROWS)}&limit=2",
        headers=_h(world, "u1"),
    ).json()
    assert len(page) == 2 and all(row["dataset_id"] == ds["id"] for row in page)

    # A legacy base embedded with another model never gets a v2 overlay.
    with world["S"]() as s:
        s.query(Dataset).filter(Dataset.id == legacy["id"]).update(
            {"settings": {"embedding_model": "some-other-model"}}
        )
        s.commit()
    try:
        rows = c.get(f"/dataset/{legacy['id']}/data?addl={ds['id']}", headers=_h(world, "u1")).json()
        assert {row["dataset_id"] for row in rows} == {legacy["id"]}
    finally:
        with world["S"]() as s:
            s.query(Dataset).filter(Dataset.id == legacy["id"]).update(
                {"settings": {"embedding_model": "fake-embed-model"}}
            )
            s.commit()
    # A stranger cannot read the private overlay.
    assert c.get(f"/dataset/{legacy['id']}/data?addl={ds['id']}", headers=_h(world, "u2")).status_code in (401, 403)


def test_convergence_lens_across_engines(world, ds, legacy, mp, blobs):
    """Phase M: GET /dataset/{id}/convergence on v2+v2, v2+legacy and
    legacy+v2 pairs — the field is computed over the same placements the
    comparative overlay draws, regions cite each side's own ids, the
    artifact is cached under a key that versions the v2 side, numeric
    item metadata weights a v2 side, and a cross-model pair is a 422."""
    c = world["client"]
    h = _h(world, "u1")
    v2b = _upload_v2(world, mp, "v2-conv")
    q = {"grid": 32, "include_labels": "false"}

    def _get(primary, addl, **extra):
        return c.get(f"/dataset/{primary}/convergence", params={"addl": addl, **q, **extra}, headers=h)

    # v2 primary, v2 overlay
    r = _get(ds["id"], v2b)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["primary_id"] == ds["id"] and body["secondary_id"] == v2b
    assert body["mode"] == "convergence" and len(body["grid"]["values"]) == 32 * 32
    assert body["regions"], "same text in the same space must converge somewhere"
    region = body["regions"][0]
    assert all(i["object_id"] >= 10**12 for i in region["items_a"] + region["items_b"])
    titles_a = {i["title"] for i in region["items_a"]}
    assert titles_a and titles_a <= {row["title"] for row in _rows(world, ds)}
    # Cached: the artifact key carries the v2 content stamps; force rewrites it.
    keys = [k for k in blobs if k.startswith(f"convergence/{ds['id']}_{v2b}_")]
    assert len(keys) == 1 and "_a" in keys[0] and "-b" in keys[0]
    blobs[keys[0]] = b'{"cached": true}'
    assert _get(ds["id"], v2b).json() == {"cached": True}
    assert _get(ds["id"], v2b, force="true").json()["primary_id"] == ds["id"]

    # v2 primary, legacy overlay (placed with the promoted projection model)
    r = _get(ds["id"], legacy["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["regions"]
    assert all(i["object_id"] >= 10**12 for i in body["regions"][0]["items_a"])
    assert all(i["object_id"] < 10**12 for i in body["regions"][0]["items_b"])

    # legacy primary, v2 overlay (transformed with the legacy reducer model)
    r = _get(legacy["id"], ds["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["regions"]
    assert all(i["object_id"] < 10**12 for i in body["regions"][0]["items_a"])
    assert all(i["object_id"] >= 10**12 for i in body["regions"][0]["items_b"])
    for mode in ("density", "gap"):
        assert _get(legacy["id"], ds["id"], mode=mode).status_code == 200

    # A v2 side is weighted by its numeric item metadata ("Team").
    r = _get(ds["id"], v2b, weight_a='{"field": "Team", "transform": "linear", "kernel": {"type": "none"}}')
    assert r.status_code == 200, r.text
    r = _get(ds["id"], v2b, weight_a='{"field": "Title", "transform": "linear", "kernel": {"type": "none"}}')
    assert r.status_code == 422 and "Team" in r.json()["detail"]

    # Another embedding model: refused, with the density hint.
    other = _make_legacy_dataset(world, blobs, "legacy-other-model", model_name="some-other-model")
    r = _get(ds["id"], other["id"])
    assert r.status_code == 422 and "density" in r.json()["detail"]
    assert _get(ds["id"], other["id"], mode="density").status_code in (200, 422)
    # ACL on the overlay.
    assert _get(ds["id"], v2b).status_code == 200
    assert c.get(f"/dataset/{ds['id']}/convergence", params={"addl": v2b, **q}, headers=_h(world, "u2")).status_code == 401


def test_agent_convergence_runs_on_v2(world, ds, mp, blobs, monkeypatch):
    """The chat agent's find_convergence on a v2 primary with a v2 overlay
    displayed returns ranked regions (no longer the v2 decline)."""
    import agentic_qa
    import convergence as convergence_mod
    from shared.ai_client.tools import ToolCall
    from shared.database.database import Dataset

    monkeypatch.setattr(
        convergence_mod, "default_label_fn",
        lambda mode, a, b, ta, tb, sa=None, sb=None: ("Space hardware", "Both talk rockets."),
    )
    with world["S"]() as s:
        v2b = s.query(Dataset.id).filter(Dataset.slug == "v2-conv").scalar()
    session = world["S"]()
    try:
        _, dispatch, cited, ui_actions = agentic_qa.build_qa_tools(
            ds["id"], session, displayed_dataset_ids=[ds["id"], v2b]
        )
        out = dispatch(ToolCall(id="c", name="find_convergence", input={})).content
        assert "not available" not in out
        assert "Space hardware" in out and "id 1000000" in out
        assert all(i >= 10**12 for i in cited) and cited
        assert any(a["type"] == "show_convergence" for a in ui_actions)
    finally:
        session.close()


def test_synthetic_idea_is_placed_in_the_v2_layout(world, ds, monkeypatch):
    """Phase O: POST /dataset/{id}/generate embeds the idea in the frozen
    space and places it with the promoted projection — a rocket idea lands
    among the space rows."""
    main = world["main"]
    monkeypatch.setattr(
        main, "get_chat_completion_response",
        lambda **kw: '{"title": "Rocket garden", "description": "rockets and satellites orbit the moon and mars"}',
    )
    monkeypatch.setattr(main, "get_chat_model", lambda: "fake-chat")
    monkeypatch.setattr(main, "is_image_generation_available", lambda: False)
    r = world["client"].post(f"/dataset/{ds['id']}/generate", json={"prompt": "a new idea"}, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    idea = r.json()
    assert idea["title"] == "Rocket garden" and idea["heroImageUrl"].startswith("https://")
    base = _rows(world, ds)
    space = [row for row in base if row["title"] in ("Orbit", "Lander", "Probe")]
    kitchen = [row for row in base if row["title"] in ("Bread", "Soup", "Cake")]
    assert min(_dist(idea, p) for p in space) < min(_dist(idea, p) for p in kitchen)


class _FakeAlignedUMAP:
    """umap.AlignedUMAP stand-in: each slice's first two dims, so the k=0
    slice is the (space, kitchen) plane the fake embedder spans."""

    def __init__(self, *a, **k):
        pass

    def fit_transform(self, slices, relations=None):
        import numpy as np

        return [np.asarray(s, dtype=float)[:, :2] for s in slices]


def _fake_subclusters(points_2d, embeddings_hd, object_ids, settings=None, min_subcluster_size=20):
    """Two clusters: space rows (more space words) and kitchen rows."""
    import numpy as np

    out = {}
    for cid, mask in ((0, embeddings_hd[:, 0] > embeddings_hd[:, 1]), (1, embeddings_hd[:, 0] <= embeddings_hd[:, 1])):
        members = [oid for oid, m in zip(object_ids, mask) if m]
        if not members:
            continue
        out[cid] = {
            "centroid_embedding": embeddings_hd[mask].mean(axis=0).tolist(),
            "centroid_2d": np.asarray(points_2d)[mask].mean(axis=0).tolist(),
            "member_ids": members,
            "size": len(members),
        }
    return out


def _import_concept_job():
    """Import the processing server's concept job beside the app under test.
    Both servers own a top-level ``utils`` package, so the namespace is
    swapped for the import and restored afterwards (the job keeps its own
    module references)."""
    import types

    def _is_helper(m):
        return m == "utils" or m.startswith("utils.")

    saved_path = list(sys.path)
    saved = {m: sys.modules[m] for m in list(sys.modules) if _is_helper(m)}
    for m in saved:
        del sys.modules[m]
    sys.path.insert(0, os.path.join(REPO, "processing_server"))
    injected_umap = False
    if importlib.util.find_spec("umap") is None:
        fake = types.ModuleType("umap")
        fake.AlignedUMAP = _FakeAlignedUMAP
        sys.modules["umap"] = fake
        injected_umap = True
    try:
        job = importlib.import_module("jobs.concept_projection_job")
        topdown = importlib.import_module("utils.topics_topdown")
    finally:
        sys.path[:] = saved_path
        for m in [m for m in list(sys.modules) if _is_helper(m)]:
            del sys.modules[m]
        sys.modules.update(saved)
        if injected_umap:
            del sys.modules["umap"]
    return job, topdown


def test_concept_projection_slider_on_v2(world, ds, mp, monkeypatch):
    """Phase N: a concept on a v2 dataset is created against the frozen
    space, the job builds every k-variant from item vectors (description
    embedded in that space, k=0 aligned to the promoted layout, variants
    stored as projections, clusters labelled from v2 item texts), and the
    slider's endpoints serve them: variants, /data?reducer_id=,
    /cluster-labels?reducer_id=, similarities; delete removes it all."""
    import asyncio
    import types

    from shared.database.database import ClusterLabel, Reducer
    from shared.database.v2.models import Projection, ProjectionPoint

    c = world["client"]
    h = _h(world, "u1")
    body = {"name": "space hardware", "description": "rockets, satellites and probes in orbit"}
    assert c.post(f"/dataset/{ds['id']}/concepts", json=body).status_code == 401
    assert c.post(f"/dataset/{ds['id']}/concepts", json=body, headers=_h(world, "u2")).status_code == 403
    r = c.post(f"/dataset/{ds['id']}/concepts", json=body, headers=h)
    assert r.status_code == 201, r.text
    concept = r.json()
    assert concept["status"] == "pending" and concept["embedding_model"] == "fake-embed-model"
    cid = concept["id"]

    job, topdown = _import_concept_job()
    fake_umap = types.ModuleType("umap")
    fake_umap.AlignedUMAP = _FakeAlignedUMAP
    monkeypatch.setattr(job, "umap", fake_umap)
    monkeypatch.setattr(job, "run_hdbscan_subclustering", _fake_subclusters)
    seen_samples = []

    async def _label(sample_texts, item_type, cluster_size, existing_labels=None, local_roots=None):
        seen_samples.append(sample_texts)
        return "cluster:" + "+".join(sorted(t["title"] for t in sample_texts.values()))

    monkeypatch.setattr(topdown, "_llm_label_cluster", _label)
    progress = []

    async def _notify(message):
        progress.append(message)

    assert asyncio.run(job.run_concept_projection_job(cid, notify=_notify)) is True

    p = c.get(f"/dataset/{ds['id']}/concepts/{cid}/progress", headers=h).json()
    assert p["status"] == "ready", p
    assert p["variant_count"] == 4
    assert any('"step": "FINALIZING"' in m for m in progress)
    # The labeller sampled v2 items (titles and chunk text), by wire id.
    assert seen_samples and all(k >= 10**12 for s in seen_samples for k in s)
    assert any("rockets" in t["text"].lower() for s in seen_samples for t in s.values())

    variants = c.get(f"/dataset/{ds['id']}/concepts/{cid}/variants", headers=h).json()
    assert [v["k"] for v in variants] == [-1.0, 0.0, 2.0, 5.0]
    base = {row["id"]: row for row in _rows(world, ds)}
    # The fake sub-clusterer splits space rows from kitchen rows — the same
    # split the base layout's cluster labels make — so each variant's
    # labels name exactly those two groups' titles.
    groups: dict = {}
    for row in base.values():
        groups.setdefault(row["cluster_topic"], set()).add(row["title"])
    expected_labels = {"cluster:" + "+".join(sorted(titles)) for titles in groups.values()}
    assert len(expected_labels) == 2
    by_k = {}
    for v in variants:
        rid = v["reducer_id"]
        rows = c.get(f"/dataset/{ds['id']}/data?reducer_id={rid}", headers=h).json()
        assert len(rows) == len(base) and all(row["id"] >= 10**12 and row["reducer_id"] == rid for row in rows)
        assert set(base) == {row["id"] for row in rows}
        labels = c.get(f"/dataset/{ds['id']}/cluster-labels?method=hdbscan&reducer_id={rid}", headers=h).json()
        assert len(labels) == 2 and {l["label"] for l in labels} == expected_labels
        for label in labels:
            assert all(m >= 10**12 for m in label["member_object_ids"])
            assert {row["id"] for row in rows if row["cluster_topic"] == label["label"]} == set(label["member_object_ids"])
            assert {row["hdbscan_cluster"] for row in rows if row["cluster_topic"] == label["label"]} == {label["cluster_id"]}
        by_k[v["k"]] = {row["id"]: row for row in rows}
    # k=0 is Procrustes-aligned to the promoted layout (the fake embedder's
    # third dimension is noise the 2-d slice drops, so the fit is close, not
    # exact); amplification along the concept moves points.
    k0, k5 = by_k[0.0], by_k[5.0]
    xs = [row["x"] for row in base.values()]
    ys = [row["y"] for row in base.values()]
    spread = max(max(xs) - min(xs), max(ys) - min(ys))
    assert max(_dist(k0[i], base[i]) for i in base) < 0.1 * spread
    assert max(_dist(k5[i], k0[i]) for i in base) > 0.1 * spread
    # The default (no reducer) view is untouched, and a foreign reducer id is a 404.
    assert {row["id"] for row in _rows(world, ds)} == set(base)
    assert c.get(f"/dataset/{ds['id']}/data?reducer_id=999999", headers=h).status_code == 404
    assert c.get(f"/dataset/{ds['id']}/cluster-labels?reducer_id=999999", headers=h).json() == []

    sims = c.get(f"/dataset/{ds['id']}/concepts/{cid}/similarities", headers=h).json()
    assert len(sims) == len(base) and all(-1.0 <= s["similarity"] <= 1.0 and s["object_id"] >= 10**12 for s in sims)
    sim_by_title = {base[s["object_id"]]["title"]: s["similarity"] for s in sims}
    assert sim_by_title["Orbit"] > sim_by_title["Bread"]

    reducer_ids = [v["reducer_id"] for v in variants]
    assert c.delete(f"/dataset/{ds['id']}/concepts/{cid}", headers=_h(world, "u2")).status_code == 403
    r = c.delete(f"/dataset/{ds['id']}/concepts/{cid}", headers=h)
    assert r.status_code == 200 and r.json()["deleted_variants"] == 4
    with world["S"]() as s:
        assert s.query(Projection).filter(Projection.method == "concept_variant", Projection.dataset_id == ds["id"]).count() == 0
        assert s.query(ClusterLabel).filter(ClusterLabel.reducer_id.in_(reducer_ids)).count() == 0
        assert s.query(Reducer).filter(Reducer.id.in_(reducer_ids)).count() == 0
        promoted = s.query(Projection).filter(Projection.dataset_id == ds["id"], Projection.state == "promoted").one()
        assert s.query(ProjectionPoint).filter(ProjectionPoint.projection_id == promoted.id).count() == len(base)
    assert c.get(f"/dataset/{ds['id']}/concepts", headers=h).json() == []


# ── ADR-081 phase 4: the local live-folder door on the v2 engine ─────

def test_live_folder_door_creates_a_v2_folder_source_and_enqueues_its_sync(world, monkeypatch, tmp_path):
    """``POST /create-live-dataset`` follows the deployment default: the
    folder becomes a v2 ``folder`` live source — frozen space, a source row
    with the group field map, one queued ``source_sync`` — exactly what
    ``POST /create-live-url-dataset`` creates for ``source_type='folder'``.
    The legacy knob keeps the legacy watcher."""
    from shared.database.database import Dataset
    from shared.database.v2.models import EmbeddingSpace, Job, Source

    watched = tmp_path / "datasets" / "notes"
    watched.mkdir(parents=True)
    (watched / "a.md").write_text("hello")
    monkeypatch.setenv("DATASETS_PATH", str(tmp_path / "datasets"))
    monkeypatch.delenv("LATENTLAB_LOCAL_FOLDER_ROOTS", raising=False)
    monkeypatch.delenv("LATENTLAB_DEFAULT_ENGINE", raising=False)

    r = world["client"].post(
        "/create-live-dataset",
        json={"name": "v2 live folder", "description": "", "public": False, "folder_path": str(watched)},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    dataset_id = r.json()["dataset_id"]
    real = str(watched.resolve())
    with world["S"]() as s:
        ds = s.get(Dataset, dataset_id)
        assert ds.data_type == "live_folder" and ds.source_type == "folder"
        assert ds.source_url == real and ds.folder_path == real
        assert ds.settings["engine"] == "v2" and ds.status == "processing"
        [source] = s.query(Source).filter(Source.dataset_id == dataset_id).all()
        assert source.adapter_type == "folder"
        assert source.config == {"source_type": "folder", "field_map": {"group": "group"}}
        assert s.query(EmbeddingSpace).filter(EmbeddingSpace.dataset_id == dataset_id).count() == 1
        jobs = s.query(Job).filter(Job.dataset_id == dataset_id).all()
        assert [(j.kind, j.state) for j in jobs] == [("source_sync", "queued")]
        # Leave nothing queued for the suites that drain the shared queue.
        for j in jobs:
            s.delete(j)
        s.commit()

    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    r = world["client"].post(
        "/create-live-dataset",
        json={"name": "legacy live folder", "description": "", "public": False, "folder_path": str(watched)},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.name == "legacy live folder").one()
        assert ds.source_type is None and not (ds.settings or {}).get("engine")
        assert s.query(Source).filter(Source.dataset_id == ds.id).count() == 0

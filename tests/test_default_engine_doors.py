"""The deployment default engine at the doors (ADR-078), against the real
FastAPI app on SQLite with storage stubbed — the harness of
``test_mirror_upload.py``, on a platform build so every door is open.

What it pins, per door, with the knob unset (built-in ``v2`` since phase P)
/ ``LATENTLAB_DEFAULT_ENGINE=legacy`` / ``=v2`` / the homescreen
``default_engine`` setting / an explicit ``settings.engine`` / a user-tier
AI Settings pin:

- ``POST /upload/sheet`` follows the default (the v2 front door is called
  with the knob unset or ``v2``, the legacy CSV path under ``legacy``) and an
  explicit ``legacy`` still wins; a user-tier
  ``engine: v2`` now ROUTES to v2 instead of stamping a legacy row that the
  legacy poller would then skip forever;
- the Algorithmic Mirror merge, which calls ``upload_sheet()`` as a plain
  function, stays on legacy under a v2 default;
- ``POST /upload/folder`` stays on legacy under a v2 default, refuses an
  explicit ``v2`` with a 422 BEFORE uploading anything, and normalises a
  user-tier pin to ``legacy`` on the row;
- ``POST /create-live-dataset`` and ``POST /create-live-url-dataset`` stay on
  legacy under a v2 default (live URL sources are explicit-only); a live URL
  request asking for both ``v2`` and author-level chunking is a 422 and
  creates no row;
- ``GET`` / ``PATCH /system-settings`` publish and store ``default_engine``
  (admin), refusing anything but ``legacy`` / ``v2``.

Under ``LATENTLAB_DEFAULT_ENGINE=legacy`` — and on the doors the default
leaves on legacy — the legacy rows these doors create carry exactly the
settings they carried before (no ``engine`` key appears).

The v2 front door itself (``_upload_sheet_v2``) is replaced by a recorder:
it needs pgvector Postgres and is pinned by ``test_redesign_p2_front_door.py``
and the Postgres app suite; this module is about WHICH door is taken.
"""

from __future__ import annotations

import importlib
import io
import json
import os
import sys
import types

import pytest


def _need(module: str):
    return pytest.importorskip(module)


_need("fastapi")
_need("multipart")
_need("sqlalchemy")
_need("bs4")
_need("pgvector")

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

FIXTURES = os.path.join(REPO, "tests", "fixtures", "mirror_exports")
MIRROR_NOTES = "algorithmic_mirror_dataset"
CSV = "title,text\nA,alpha text about apples\nB,beta text about bees\n"


# --- Heavy-native-lib stubs (verbatim pattern of test_mirror_upload.py) ---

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


def _evict_pathless_stubs(prefixes):
    for name in list(sys.modules):
        if not any(name == p or name.startswith(p + ".") for p in prefixes):
            continue
        mod = sys.modules[name]
        if getattr(mod, "__file__", None) is None and not hasattr(mod, "__path__"):
            del sys.modules[name]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from tests.conftest import evict_pathless_shared_stubs

    evict_pathless_shared_stubs()
    _evict_pathless_stubs(("sklearn",))

    os.environ.setdefault("AUTH_SECRET", "engine-suite-secret-0123456789abcdef0123456789abcdef")
    os.environ["DB_LOCAL"] = "true"
    os.environ.setdefault("DB_HOST", "localhost")
    os.environ.setdefault("DB_PORT", "5433")
    os.environ.setdefault("DB_USER", "test")
    os.environ.setdefault("DB_PASSWORD", "test")
    os.environ.setdefault("DB_NAME", "test")
    os.environ["OBJECT_STORAGE_TYPE"] = "minio"
    os.environ.setdefault("STORAGE_NAME", "test-bucket")
    os.environ.setdefault("STORAGE_HOST", "localhost:59999")
    os.environ.setdefault("MINIO_ROOT_USER", "test")
    os.environ.setdefault("MINIO_ROOT_PASSWORD", "test-secret")
    # Every door decides the embedding pair before creating the row.
    os.environ["EMBEDDING_PROVIDER"] = "openai"
    os.environ["EMBEDDING_MODEL"] = "text-embedding-3-small"
    os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")
    # Local live folders need a browse root.
    datasets_root = tmp_path_factory.mktemp("datasets")
    (datasets_root / "corpus").mkdir()
    os.environ["DATASETS_PATH"] = str(datasets_root)
    # The platform build opens every door.
    previous_app = os.environ.get("LATENTLAB_APP")
    os.environ["LATENTLAB_APP"] = "platform"
    previous_knob = os.environ.pop("LATENTLAB_DEFAULT_ENGINE", None)

    _install_stubs()

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import shared.database.database as legacy_db
    from shared.database.database import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)
    old_session_local = legacy_db.SessionLocal
    legacy_db.SessionLocal = S

    # app_server/main.py imports its helpers as top-level `utils.*` /
    # `format.*`, so it must be imported with app_server/ first on sys.path
    # and without processing_server/ (whose own `utils` package would
    # shadow them). Both namespaces are snapshotted and put back at
    # teardown: this module sorts early in a full run, and a later suite
    # importing processing_server's `utils.clustering` must not find the
    # app server's `utils` package already bound to that name.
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

    def _sqlite_database():
        db = S(expire_on_commit=False)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[main.get_database] = _sqlite_database

    blobs = {}
    orig_upload_csv, orig_upload_file = main.upload_csv, main.upload_file

    def _upload_csv(csv_string, name):
        blobs[name] = csv_string
        return True

    def _upload_file(contents, name, *a, **k):
        blobs[name] = contents
        return True

    main.upload_csv = _upload_csv
    main.upload_file = _upload_file

    # The v2 front door needs pgvector Postgres; here only WHICH door is
    # taken matters, so record the call and answer like the real one.
    v2_calls = []
    orig_v2 = main._upload_sheet_v2

    def _v2_recorder(body, sheet_data, field_map, current_user, session, request_overrides, notes):
        v2_calls.append({
            "slug": body.slug, "rows": len(sheet_data), "field_map": dict(field_map),
            "request_overrides": request_overrides, "notes": notes,
        })
        return True

    main._upload_sheet_v2 = _v2_recorder

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)
    current = {"user": None}
    main.app.dependency_overrides[main.get_current_user] = lambda: current["user"]

    yield {
        "main": main, "client": client, "current": current, "blobs": blobs,
        "S": S, "v2_calls": v2_calls, "datasets_root": str(datasets_root),
    }

    main.app.dependency_overrides.pop(main.get_current_user, None)
    main.app.dependency_overrides.pop(main.get_database, None)
    main.upload_csv, main.upload_file = orig_upload_csv, orig_upload_file
    main._upload_sheet_v2 = orig_v2
    legacy_db.SessionLocal = old_session_local
    sys.path[:] = saved_sys_path
    for mod in [m for m in list(sys.modules) if _is_helper_ns(m)]:
        del sys.modules[mod]
    sys.modules.update(saved_helper_modules)
    if previous_app is None:
        os.environ.pop("LATENTLAB_APP", None)
    else:
        os.environ["LATENTLAB_APP"] = previous_app
    if previous_knob is not None:
        os.environ["LATENTLAB_DEFAULT_ENGINE"] = previous_knob


@pytest.fixture(autouse=True)
def _clean(world, monkeypatch):
    """Knob unset, live system settings empty, recorder cleared, per test."""
    monkeypatch.delenv("LATENTLAB_DEFAULT_ENGINE", raising=False)
    settings_mod = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(settings_mod, "get_system_settings", lambda: {})
    world["v2_calls"].clear()
    world["current"]["user"] = types.SimpleNamespace(
        id=1, email="user1@example.com", settings=None, role="user", tenant_id=None
    )
    yield


def _user(world, **attrs):
    base = dict(id=1, email="user1@example.com", settings=None, role="user", tenant_id=None)
    base.update(attrs)
    world["current"]["user"] = types.SimpleNamespace(**base)


def _system(monkeypatch, **values):
    settings_mod = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(settings_mod, "get_system_settings", lambda: dict(values))


def _dataset(world, slug):
    from shared.database import Dataset

    with world["S"]() as s:
        return s.query(Dataset).filter(Dataset.slug == slug).first()


def _sheet_body(slug, settings=None):
    body = {
        "name": slug, "slug": slug, "description": "d", "public": False, "topics": [],
        "csv_string": CSV, "field_map": {"title": "title", "text": "text"},
    }
    if settings is not None:
        body["settings"] = settings
    return body


def _post_sheet(world, slug, settings=None):
    return world["client"].post("/upload/sheet", json=_sheet_body(slug, settings))


def _post_folder(world, slug, settings_json=None):
    data = {
        "slug": slug, "name": slug, "description": "d", "public": "false",
        "creation_dates": ["1700000000000"],
    }
    if settings_json is not None:
        data["settings_json"] = settings_json
    return world["client"].post(
        "/upload/folder",
        data=data,
        files={"files": ("note.txt", b"some plain text", "text/plain")},
    )


# ===========================================================================
# POST /upload/sheet (CSV + Google Sheets + the SDK / MCP upload_csv tool)
# ===========================================================================

# A CSV whose image and link columns carry the canonical names, posted with
# the field map exactly as /infer_columns answers it (concept keys, a null
# for the field with no match) — what a hand-rolled SDK / agent call sends.
IMAGE_CSV = (
    "title,text,image,link,group\n"
    "A,alpha text about apples,https://img.example/a.png,https://ex.example/a,fruit\n"
    "B,beta text about bees,https://img.example/b.png,https://ex.example/b,insect\n"
)
INFER_VOCABULARY = {
    "embedding": "text", "title": "title", "color_assignment": "group",
    "image_url": "image", "link_url": "link", "date": None,
}


def _post_image_sheet(world, slug, settings=None):
    body = {
        "name": slug, "slug": slug, "description": "d", "public": False, "topics": [],
        "csv_string": IMAGE_CSV, "field_map": dict(INFER_VOCABULARY),
    }
    if settings is not None:
        body["settings"] = settings
    return world["client"].post("/upload/sheet", json=body)


def test_sheet_infer_columns_vocabulary_maps_image_and_link_on_the_v2_door(world):
    """The emoji dataset: 3,951 image URLs in a metadata column, no tiles —
    the upload forwarded /infer_columns' `image_url` / `link_url` keys and
    the identity pass saw those columns as already mapped."""
    r = _post_image_sheet(world, "sheet-infer-vocab-v2")
    assert r.status_code == 200, r.text
    assert len(world["v2_calls"]) == 1
    fm = world["v2_calls"][0]["field_map"]
    assert fm["image"] == "image" and fm["link"] == "link"
    assert fm["text"] == "text" and fm["group"] == "group" and fm["title"] == "title"
    assert "image_url" not in fm and "link_url" not in fm and "embedding" not in fm
    assert "date" not in fm  # the null answer is dropped, not pinned to nothing


def test_sheet_infer_columns_vocabulary_keeps_image_and_link_on_the_legacy_door(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    r = _post_image_sheet(world, "sheet-infer-vocab-legacy")
    assert r.status_code == 200, r.text
    assert world["v2_calls"] == []
    import csv as _csv

    rows = list(_csv.DictReader(io.StringIO(world["blobs"]["data/sheet-infer-vocab-legacy/converted_data.csv"])))
    assert [row["image"] for row in rows] == ["https://img.example/a.png", "https://img.example/b.png"]
    assert [row["link"] for row in rows] == ["https://ex.example/a", "https://ex.example/b"]
    assert [row["group"] for row in rows] == ["fruit", "insect"]
    assert [row["text"] for row in rows] == ["alpha text about apples", "beta text about bees"]


def test_sheet_explicit_canonical_mapping_beats_the_concept_key(world):
    body = {
        "name": "sheet-canonical-wins", "slug": "sheet-canonical-wins", "description": "d",
        "public": False, "topics": [], "csv_string": IMAGE_CSV,
        "field_map": {"title": "title", "text": "text", "image": "link", "image_url": "image"},
    }
    r = world["client"].post("/upload/sheet", json=body)
    assert r.status_code == 200, r.text
    fm = world["v2_calls"][0]["field_map"]
    assert fm["image"] == "link" and "image_url" not in fm

def test_sheet_knob_unset_takes_the_v2_front_door(world):
    """The built-in default is v2 (phase P): a plain CSV upload with no
    knob anywhere goes through the v2 front door."""
    r = _post_sheet(world, "s-unset")
    assert r.status_code == 200, r.text
    assert [c["slug"] for c in world["v2_calls"]] == ["s-unset"]
    assert world["v2_calls"][0]["request_overrides"] in (None, {})
    assert "data/s-unset/converted_data.csv" not in world["blobs"]
    assert _dataset(world, "s-unset") is None


def test_sheet_env_knob_legacy_keeps_the_legacy_door_and_the_row_unchanged(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    r = _post_sheet(world, "s-legacy")
    assert r.status_code == 200, r.text
    assert world["v2_calls"] == []
    ds = _dataset(world, "s-legacy")
    assert ds is not None and ds.data_type == "csv"
    # No seed at all (user has no settings): exactly what the door stored
    # before ADR-078 — no `engine` key sneaks in.
    assert not (ds.settings or {}).get("engine")
    assert "data/s-legacy/converted_data.csv" in world["blobs"]


def test_sheet_env_knob_v2_takes_the_v2_front_door(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    r = _post_sheet(world, "s-env-v2")
    assert r.status_code == 200, r.text
    assert [c["slug"] for c in world["v2_calls"]] == ["s-env-v2"]
    assert world["v2_calls"][0]["rows"] == 2
    assert world["v2_calls"][0]["notes"] is None
    # The legacy path never ran: no converted CSV, no legacy row.
    assert "data/s-env-v2/converted_data.csv" not in world["blobs"]
    assert _dataset(world, "s-env-v2") is None


def test_sheet_ai_settings_default_overrides_the_env_var(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    _system(monkeypatch, default_engine="v2")
    assert _post_sheet(world, "s-sys-v2").status_code == 200
    assert [c["slug"] for c in world["v2_calls"]] == ["s-sys-v2"]

    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    _system(monkeypatch, default_engine="legacy")
    assert _post_sheet(world, "s-sys-legacy").status_code == 200
    assert [c["slug"] for c in world["v2_calls"]] == ["s-sys-v2"]
    assert _dataset(world, "s-sys-legacy") is not None


def test_sheet_explicit_legacy_beats_a_v2_default(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    r = _post_sheet(world, "s-explicit-legacy", settings={"engine": "legacy"})
    assert r.status_code == 200, r.text
    assert world["v2_calls"] == []
    ds = _dataset(world, "s-explicit-legacy")
    assert ds is not None and ds.settings.get("engine") == "legacy"


def test_sheet_explicit_v2_with_the_knob_unset_still_routes_v2(world):
    """The pre-ADR-078 opt-in keeps working unchanged."""
    r = _post_sheet(world, "s-explicit-v2", settings={"engine": "v2"})
    assert r.status_code == 200, r.text
    assert [c["slug"] for c in world["v2_calls"]] == ["s-explicit-v2"]
    assert world["v2_calls"][0]["request_overrides"] == {"engine": "v2"}


def test_sheet_user_tier_pin_now_routes_instead_of_stamping_a_dead_row(world):
    """A user whose AI Settings pin engine=v2 used to get a LEGACY row
    stamped engine=v2 (the request-only check missed the user tier), which
    the legacy poller skipped and no v2 job ever advanced."""
    _user(world, settings={"engine": "v2"})
    r = _post_sheet(world, "s-user-pin")
    assert r.status_code == 200, r.text
    assert [c["slug"] for c in world["v2_calls"]] == ["s-user-pin"]
    assert _dataset(world, "s-user-pin") is None


def test_sheet_user_tier_pin_legacy_beats_a_v2_default(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    _user(world, settings={"engine": "legacy"})
    assert _post_sheet(world, "s-user-legacy").status_code == 200
    assert world["v2_calls"] == []
    assert _dataset(world, "s-user-legacy").settings.get("engine") == "legacy"


# ===========================================================================
# The Algorithmic Mirror merge (calls upload_sheet() as a plain function)
# ===========================================================================

def test_mirror_merge_stays_legacy_under_a_v2_default(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    with open(os.path.join(FIXTURES, "netflix_ViewingHistory.csv"), "rb") as fh:
        netflix = fh.read()
    r = world["client"].post(
        "/merge_social_media_files_to_sparse_csv",
        data={"slug": "mirror-v2-default"},
        files={"netflix": ("ViewingHistory.csv", netflix)},
    )
    assert r.status_code == 200, r.text
    assert world["v2_calls"] == []
    ds = _dataset(world, "mirror-v2-default")
    assert ds is not None and ds.notes == MIRROR_NOTES
    assert not (ds.settings or {}).get("engine")
    assert "data/mirror-v2-default/converted_data.csv" in world["blobs"]


def test_mirror_merge_under_a_v2_default_with_a_user_pin_is_still_legacy(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    _user(world, settings={"engine": "v2"})
    with open(os.path.join(FIXTURES, "netflix_ViewingHistory.csv"), "rb") as fh:
        netflix = fh.read()
    r = world["client"].post(
        "/merge_social_media_files_to_sparse_csv",
        data={"slug": "mirror-user-pin"},
        files={"netflix": ("ViewingHistory.csv", netflix)},
    )
    assert r.status_code == 200, r.text
    assert world["v2_calls"] == []
    ds = _dataset(world, "mirror-user-pin")
    assert ds.notes == MIRROR_NOTES and ds.settings.get("engine") == "legacy"


# ===========================================================================
# POST /upload/folder
# ===========================================================================

def test_folder_knob_unset_is_legacy_and_unchanged(world):
    r = _post_folder(world, "f-unset")
    assert r.status_code == 201, r.text
    ds = _dataset(world, "f-unset")
    assert ds is not None and ds.data_type == "folder"
    assert not (ds.settings or {}).get("engine")
    assert "data/f-unset/content/note.txt" in world["blobs"]


def test_folder_stays_legacy_under_a_v2_default(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    r = _post_folder(world, "f-v2-default")
    assert r.status_code == 201, r.text
    ds = _dataset(world, "f-v2-default")
    assert ds is not None and ds.data_type == "folder"
    assert (ds.settings or {}).get("engine") != "v2"


def test_folder_explicit_v2_is_422_before_anything_is_uploaded(world):
    r = _post_folder(world, "f-explicit-v2", settings_json=json.dumps({"engine": "v2"}))
    assert r.status_code == 422, r.text
    assert "folder uploads have no v2 lane" in r.json()["detail"]
    assert _dataset(world, "f-explicit-v2") is None
    assert "data/f-explicit-v2/content/note.txt" not in world["blobs"]


def test_folder_explicit_legacy_is_fine(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    r = _post_folder(world, "f-explicit-legacy", settings_json=json.dumps({"engine": "legacy"}))
    assert r.status_code == 201, r.text
    assert _dataset(world, "f-explicit-legacy").settings.get("engine") == "legacy"


def test_folder_user_tier_pin_is_normalised_to_legacy_on_the_row(world):
    """Before ADR-078 this produced a folder dataset stamped engine=v2 that
    the legacy poller skipped forever (nothing v2 ever ingests a folder)."""
    _user(world, settings={"engine": "v2", "topic_mode": "top_down"})
    r = _post_folder(world, "f-user-pin")
    assert r.status_code == 201, r.text
    ds = _dataset(world, "f-user-pin")
    assert ds.settings.get("engine") == "legacy"
    assert ds.settings.get("topic_mode") == "top_down"


# ===========================================================================
# POST /create-live-dataset (local live folder)
# ===========================================================================

@pytest.fixture()
def v2_live(world, monkeypatch):
    """The v2 start-up of a live source needs pgvector Postgres; here only
    WHICH engine the row is created on matters, so record the call."""
    started = []
    monkeypatch.setattr(
        world["main"], "_start_v2_live_source",
        lambda session, ds: started.append((ds.id, ds.source_type, ds.source_url)),
    )
    return started


def _live_folder(world, name, **extra):
    body = {"name": name, "description": "", "public": False, "folder_name": "corpus"}
    body.update(extra)
    return world["client"].post("/create-live-dataset", json=body)


def test_live_folder_follows_the_default_as_a_v2_folder_source(world, v2_live):
    """ADR-081 phase 4: with the knob unset the local live-folder door
    creates the same dataset the live-URL door creates for
    source_type='folder' — on the v2 engine."""
    import os

    r = _live_folder(world, "lf-v2")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "success" and r.json()["slug"]
    from shared.database import Dataset

    corpus = os.path.realpath(os.path.join(world["datasets_root"], "corpus"))
    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.data_type == "live_folder" and ds.source_type == "folder"
    assert ds.source_url == corpus and ds.folder_path == corpus
    assert ds.settings.get("engine") == "v2"
    assert ds.settings.get("embedding_model") == "text-embedding-3-small"
    assert v2_live == [(ds.id, "folder", corpus)]


def test_live_folder_legacy_knob_keeps_the_legacy_watcher_and_the_row_unchanged(
    world, monkeypatch, v2_live
):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    r = _live_folder(world, "lf-legacy")
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.name == "lf-legacy").first()
    assert ds is not None and ds.data_type == "live_folder" and ds.source_type is None
    assert not (ds.settings or {}).get("engine")
    assert v2_live == []


def test_live_folder_user_pin_legacy_beats_a_v2_default(world, v2_live):
    _user(world, settings={"engine": "legacy"})
    r = _live_folder(world, "lf-pin")
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.name == "lf-pin").first()
    assert ds.source_type is None and v2_live == []


def test_live_folder_outside_the_folder_allowlist_stays_on_the_legacy_watcher(
    world, monkeypatch, tmp_path, v2_live, caplog
):
    """The picker's root and the v2 folder-source allowlist are separate
    deployment decisions (a Docker mount path the allowlist does not name,
    for one). A folder the allowlist refuses is still watched — by the
    legacy engine, with the reason logged; never a 403 on this door."""
    import logging

    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "elsewhere"))
    with caplog.at_level(logging.INFO):
        r = _live_folder(world, "lf-outside")
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.name == "lf-outside").first()
    assert ds is not None and ds.source_type is None
    assert not (ds.settings or {}).get("engine")
    assert v2_live == []
    assert "not a permitted v2 folder source" in caplog.text


# ===========================================================================
# POST /create-live-url-dataset (git / gdrive / folder source types)
# ===========================================================================

def _live_url_body(name, settings=None):
    body = {
        "name": name, "source_url": "https://example.com/org/repo.git",
        "source_type": "git", "source_ref": "main", "description": "", "public": False,
    }
    if settings is not None:
        body["settings"] = settings
    return body


def test_live_url_stays_legacy_under_a_v2_default(world, monkeypatch):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "v2")
    r = world["client"].post("/create-live-url-dataset", json=_live_url_body("lu-v2-default"))
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.source_type == "git"
    assert not (ds.settings or {}).get("engine")
    # Legacy live datasets are born pending for the legacy poller.
    assert ds.status != "processing"


def _folder_source_body(name, path):
    body = _live_url_body(name)
    body.update(source_type="folder", source_url=str(path))
    return body


def test_live_url_folder_source_follows_the_default(world, monkeypatch, tmp_path, v2_live):
    """The local ``folder`` source (the door filescape's New Landscape
    sheet posts to) has its own parity row, at the default since ADR-081
    phase 4: no engine in the request still creates a v2 dataset, while a
    git source on the same endpoint stays legacy."""
    watched = tmp_path / "watched"
    watched.mkdir()
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    r = world["client"].post("/create-live-url-dataset", json=_folder_source_body("lu-folder", watched))
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.source_type == "folder" and ds.folder_path == str(watched.resolve())
    assert ds.settings.get("engine") == "v2"
    assert v2_live == [(ds.id, "folder", str(watched.resolve()))]

    r = world["client"].post("/create-live-url-dataset", json=_live_url_body("lu-git-still-legacy"))
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        git = s.get(Dataset, r.json()["dataset_id"])
    assert not (git.settings or {}).get("engine") and len(v2_live) == 1


def test_live_url_folder_source_stays_legacy_under_the_legacy_knob(
    world, monkeypatch, tmp_path, v2_live
):
    watched = tmp_path / "watched"
    watched.mkdir()
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    r = world["client"].post("/create-live-url-dataset", json=_folder_source_body("lu-folder-legacy", watched))
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.source_type == "folder" and not (ds.settings or {}).get("engine")
    assert ds.status != "processing" and v2_live == []


# ── source_type="apple_mail" (ADR-082): filescape desktop, macOS, v2 ──

@pytest.fixture()
def mail_store(tmp_path, monkeypatch):
    """A synthetic Mail directory under an allowlisted root, on a "Mac"
    running the filescape desktop app."""
    import sys as _sys

    store = tmp_path / "Library" / "Mail"
    (store / "V10").mkdir(parents=True)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LATENTLAB_APP", "filescape")
    monkeypatch.setenv("LATENTLAB_SURFACE", "electron")
    monkeypatch.setattr(_sys, "platform", "darwin")
    return store


def _mail_body(store, settings=None):
    body = {"name": "Mail", "source_type": "apple_mail", "source_url": str(store), "public": False}
    if settings is not None:
        body["settings"] = settings
    return body


def test_apple_mail_is_a_v2_dataset_whatever_the_default_engine(world, mail_store, monkeypatch, v2_live):
    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")   # no legacy lane exists for mail
    _user(world, settings={"engine": "legacy"})                # nor does a user pin change that
    r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store))
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.data_type == "live_folder" and ds.source_type == "apple_mail"
    assert ds.source_url == str(mail_store.resolve()) and ds.settings["engine"] == "v2"
    assert ds.sync_interval_seconds == 300 and ds.webhook_secret is None
    assert v2_live == [(ds.id, "apple_mail", str(mail_store.resolve()))]
    # A mail map grows from its newest messages to the whole store, so the
    # layouts rebuilt as it grows are promoted; no cap is stamped.
    assert ds.settings["auto_promote"] is True and "mail_max_messages" not in ds.settings


def test_apple_mail_settings_are_kept_and_an_explicit_legacy_is_refused(world, mail_store, v2_live):
    r = world["client"].post(
        "/create-live-url-dataset",
        json=_mail_body(mail_store, {"mail_max_messages": 500, "mail_strip_quoted": False}),
    )
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.settings["mail_max_messages"] == 500 and ds.settings["mail_strip_quoted"] is False

    r = world["client"].post(
        "/create-live-url-dataset", json=_mail_body(mail_store, {"auto_promote": False})
    )
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        assert s.get(Dataset, r.json()["dataset_id"]).settings["auto_promote"] is False

    r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store, {"engine": "legacy"}))
    assert r.status_code == 422 and "v2 engine only" in r.json()["detail"]
    assert len(v2_live) == 2


def test_apple_mail_is_refused_outside_the_filescape_desktop_app(world, mail_store, monkeypatch, v2_live):
    for app, surface in (("platform", "web"), ("platform", "electron"), ("filescape", "web"), ("mirror", "web")):
        monkeypatch.setenv("LATENTLAB_APP", app)
        monkeypatch.setenv("LATENTLAB_SURFACE", surface)
        r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store))
        assert r.status_code == 404, (app, surface, r.text)
        assert "'mail' upload method" in r.json()["detail"]
    assert v2_live == []


def test_apple_mail_says_what_is_wrong_before_creating_anything(world, mail_store, monkeypatch, v2_live, tmp_path):
    import sys as _sys

    from shared import live_sources
    from shared.database import Dataset

    def _count():
        with world["S"]() as s:
            return s.query(Dataset).filter(Dataset.source_type == "apple_mail").count()

    before = _count()

    # macOS has not granted Full Disk Access.
    def _denied(path):
        raise PermissionError(1, "Operation not permitted", path)

    with monkeypatch.context() as m:
        m.setattr(live_sources, "apple_mail_store", _denied)
        r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store))
    assert r.status_code == 403 and "Full Disk Access" in r.json()["detail"]

    # Mail was never set up (no V<n> store).
    empty = tmp_path / "Library" / "Empty"
    empty.mkdir()
    r = world["client"].post("/create-live-url-dataset", json=_mail_body(empty))
    assert r.status_code == 400 and "Set up Apple Mail" in r.json()["detail"]

    # Outside the folder allowlist.
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "elsewhere"))
    r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store))
    assert r.status_code == 403
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))

    # Not a Mac.
    monkeypatch.setattr(_sys, "platform", "linux")
    r = world["client"].post("/create-live-url-dataset", json=_mail_body(mail_store))
    assert r.status_code == 400 and "macOS only" in r.json()["detail"]

    assert _count() == before and v2_live == []


def test_live_url_explicit_v2_plus_author_chunking_is_422_with_no_row(world):
    r = world["client"].post(
        "/create-live-url-dataset",
        json=_live_url_body("lu-author", settings={"engine": "v2", "code_chunking_method": "author"}),
    )
    assert r.status_code == 422, r.text
    assert "author" in r.json()["detail"]
    from shared.database import Dataset

    with world["S"]() as s:
        assert s.query(Dataset).filter(Dataset.name == "lu-author").first() is None


def test_live_url_user_pin_v2_plus_author_chunking_falls_back_to_legacy(world):
    _user(world, settings={"engine": "v2"})
    r = world["client"].post(
        "/create-live-url-dataset",
        json=_live_url_body("lu-author-pin", settings={"code_chunking_method": "author"}),
    )
    assert r.status_code == 200, r.text
    from shared.database import Dataset

    with world["S"]() as s:
        ds = s.get(Dataset, r.json()["dataset_id"])
    assert ds.settings.get("engine") == "legacy"
    assert ds.settings.get("code_chunking_method") == "author"


# ===========================================================================
# /system-settings: the homescreen tier of the knob
# ===========================================================================

def test_system_settings_publish_the_default_engine(world, monkeypatch):
    # GET /system-settings is the deployment tier: admin only.
    _user(world, role="admin")
    r = world["client"].get("/system-settings")
    assert r.status_code == 200, r.text
    assert r.json()["default_engine"] == "v2"  # the built-in default
    assert r.json()["_sources"]["default_engine"] == "env"

    monkeypatch.setenv("LATENTLAB_DEFAULT_ENGINE", "legacy")
    assert world["client"].get("/system-settings").json()["default_engine"] == "legacy"

    _system(monkeypatch, default_engine="legacy")
    body = world["client"].get("/system-settings").json()
    assert body["default_engine"] == "legacy"
    assert body["_sources"]["default_engine"] == "db"


def test_patch_system_settings_stores_and_validates_default_engine(world):
    from shared.database import SystemSettings

    _user(world, role="admin")
    c = world["client"]

    r = c.patch("/system-settings", json={"default_engine": "v3"})
    assert r.status_code == 422, r.text
    with world["S"]() as s:
        row = s.query(SystemSettings).filter(SystemSettings.id == 1).first()
        assert row is None or "default_engine" not in (row.settings or {})

    r = c.patch("/system-settings", json={"default_engine": " V2 "})
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        row = s.query(SystemSettings).filter(SystemSettings.id == 1).first()
        assert row.settings.get("default_engine") == "v2"

    # "" clears the key so the environment variable applies again.
    r = c.patch("/system-settings", json={"default_engine": ""})
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        row = s.query(SystemSettings).filter(SystemSettings.id == 1).first()
        assert "default_engine" not in (row.settings or {})


def test_patch_system_settings_default_engine_is_admin_only(world):
    _user(world, role="user")
    r = world["client"].patch("/system-settings", json={"default_engine": "v2"})
    assert r.status_code == 403, r.text

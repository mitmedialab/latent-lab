"""Security fixes on the app server, against the REAL FastAPI app on SQLite
with storage stubbed (the harness of ``test_default_engine_doors.py``),
pinned to the legacy engine so ``/upload/sheet`` runs end to end.

What it pins:

- the NextAuth adapter's routes (``/v1/auth/users/{id}``,
  ``/users/by-email/{email}``, ``/oauth/callback``,
  ``/verification/request``) answer 401 without the ``X-Latentlab-Internal``
  header and work with it — or for an admin session;
- a ``file://`` link on a CSV dataset is never served; a live-folder
  dataset serves files inside its own tree only;
- ``GET /dataset/{id}``, ``/progress``, ``/topics``, ``/keyword-search``,
  ``/topic/{id}`` apply the public-or-owner read gate; ``owner_email`` is
  redacted for anyone but the owner / an admin, on the list too;
- atlas / thumbnail PNGs need read access or the signed URL the gated
  ``/atlas`` route hands out (deck.gl loads tiles without cookies);
- slugs: 422 for a malformed one, 409 ``slug already exists``, both before
  any storage write; the response carries the final slug and id;
- ``/upload/folder``: slug checks, the per-file size cap, base-named keys;
  the dead ``/upload/folder_path`` and ``/email-to-notion`` doors are gone;
- the login limiter answers 429; ``LATENTLAB_ALLOW_REGISTRATION=false``
  makes ``/register`` a 403 and ``GET /v1/app`` says so;
- ``/system-settings`` (GET), ``PATCH /live-folders/root`` and
  ``/ollama/pull`` are admin-only; ``GET /live-folders`` needs a session;
- the Drive OAuth callback refuses to postMessage to ``"*"`` and requires
  the state token's purpose;
- ``/device/start`` sweeps stale rows; processing-server control calls
  carry the internal header; the slug generator draws from ``secrets``.
"""

from __future__ import annotations

import datetime as _dt
import importlib
import json
import os
import re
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
_need("jwt")

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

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
    "playwright", "playwright.async_api", "lap",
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


OWNER, STRANGER, ADMIN = 1, 2, 3


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from tests.conftest import evict_pathless_shared_stubs

    evict_pathless_shared_stubs()
    _evict_pathless_stubs(("sklearn",))

    os.environ.setdefault("AUTH_SECRET", "security-suite-secret-0123456789abcdef0123456789abcdef")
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
    os.environ["EMBEDDING_PROVIDER"] = "openai"
    os.environ["EMBEDDING_MODEL"] = "text-embedding-3-small"
    os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")
    datasets_root = tmp_path_factory.mktemp("datasets")
    os.environ["DATASETS_PATH"] = str(datasets_root)
    previous_app = os.environ.get("LATENTLAB_APP")
    os.environ["LATENTLAB_APP"] = "platform"
    # The legacy engine runs end to end on SQLite; the v2 door needs pgvector.
    previous_engine = os.environ.get("LATENTLAB_DEFAULT_ENGINE")
    os.environ["LATENTLAB_DEFAULT_ENGINE"] = "legacy"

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

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)
    current = {"user": None}
    main.app.dependency_overrides[main.get_current_user] = lambda: current["user"]

    # Users the JWT path can resolve (the adapter-route tests sign in for
    # real), and the datasets the gates are checked against.
    from shared.database import Dataset, Object, Topic
    from shared.database.models.auth import User

    tree = tmp_path_factory.mktemp("live_tree")
    (tree / "inside.txt").write_text("inside the dataset tree\n")

    with S() as s:
        s.add_all([
            User(id=OWNER, email="user1@example.com", settings={}, role="user"),
            User(id=STRANGER, email="user2@example.com", settings={}, role="user"),
            User(id=ADMIN, email="admin@example.com", settings={}, role="admin"),
        ])
        s.flush()
        priv = Dataset(
            name="sec-private", slug="sec-private", description="d", owner_id=str(OWNER),
            owner_email="user1@example.com", public=False, data_type="csv", status="complete",
        )
        pub = Dataset(
            name="sec-public", slug="sec-public", description="d", owner_id=str(OWNER),
            owner_email="user1@example.com", public=True, data_type="csv", status="complete",
        )
        live = Dataset(
            name="sec-live", slug="sec-live", description="d", owner_id=str(OWNER),
            owner_email="user1@example.com", public=True, data_type="live_folder",
            status="complete", folder_path=str(tree),
        )
        git = Dataset(
            name="sec-git", slug="sec-git", description="d", owner_id=str(OWNER),
            owner_email="user1@example.com", public=False, data_type="live_folder",
            status="complete", source_type="git", source_url="https://github.com/x/y",
            sync_paused=False,
        )
        s.add_all([priv, pub, live, git])
        s.flush()
        passwd_in_csv = Object(
            title="passwd", text="t", link="file:///etc/passwd", embedding=[0.0, 0.0],
            dataset_id=priv.id,
        )
        inside = Object(
            title="inside.txt", text="t", link=f"file://{tree / 'inside.txt'}",
            embedding=[0.0, 0.0], dataset_id=live.id,
        )
        outside = Object(
            title="passwd", text="t", link="file:///etc/passwd", embedding=[0.0, 0.0],
            dataset_id=live.id,
        )
        topic = Topic(dataset_id=priv.id, text="secret topic")
        s.add_all([passwd_in_csv, inside, outside, topic])
        s.commit()
        ids = {
            "priv": priv.id, "pub": pub.id, "live": live.id, "git": git.id,
            "passwd_in_csv": passwd_in_csv.id, "inside": inside.id, "outside": outside.id,
            "topic": topic.id,
        }

    yield {
        "main": main, "client": client, "current": current, "blobs": blobs, "S": S,
        "ids": ids, "tree": str(tree),
    }

    main.app.dependency_overrides.pop(main.get_current_user, None)
    main.app.dependency_overrides.pop(main.get_database, None)
    main.upload_csv, main.upload_file = orig_upload_csv, orig_upload_file
    legacy_db.SessionLocal = old_session_local
    sys.path[:] = saved_sys_path
    for mod in [m for m in list(sys.modules) if _is_helper_ns(m)]:
        del sys.modules[mod]
    sys.modules.update(saved_helper_modules)
    if previous_app is None:
        os.environ.pop("LATENTLAB_APP", None)
    else:
        os.environ["LATENTLAB_APP"] = previous_app
    if previous_engine is None:
        os.environ.pop("LATENTLAB_DEFAULT_ENGINE", None)
    else:
        os.environ["LATENTLAB_DEFAULT_ENGINE"] = previous_engine


@pytest.fixture(autouse=True)
def _clean(world, monkeypatch):
    """Owner signed in, limiters empty, no stray env, per test."""
    import rate_limit

    rate_limit.reset_all()
    monkeypatch.delenv(rate_limit.DISABLE_ENV, raising=False)
    monkeypatch.delenv("LATENTLAB_ALLOW_REGISTRATION", raising=False)
    monkeypatch.delenv("LATENTLAB_MAX_UPLOAD_BYTES", raising=False)
    settings_mod = importlib.import_module("shared.ai_client.settings")
    monkeypatch.setattr(settings_mod, "get_system_settings", lambda: {})
    _as(world, OWNER)
    yield


def _as(world, user_id, role="user"):
    if user_id is None:
        world["current"]["user"] = None
        return
    world["current"]["user"] = types.SimpleNamespace(
        id=user_id, email=f"user{user_id}@example.com", settings=None, role=role, tenant_id=None
    )


def _jwt(user_id):
    import jwt as pyjwt

    return pyjwt.encode(
        {
            "sub": str(user_id),
            "email": f"user{user_id}@example.com",
            "exp": _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=1),
        },
        os.environ["AUTH_SECRET"],
        algorithm="HS256",
    )


def _bearer(user_id):
    return {"Authorization": f"Bearer {_jwt(user_id)}"}


def _internal_header():
    from shared.auth.internal_token import HEADER_NAME, internal_token

    return {HEADER_NAME: internal_token()}


def _sheet_body(slug):
    return {
        "name": slug, "slug": slug, "description": "d", "public": False, "topics": [],
        "csv_string": CSV, "field_map": {"title": "title", "text": "text"},
    }


def _folder_post(world, slug, filename="note.txt", content=b"some plain text"):
    return world["client"].post(
        "/upload/folder",
        data={"slug": slug, "name": slug, "description": "d", "public": "false",
              "creation_dates": ["1700000000000"]},
        files={"files": (filename, content, "text/plain")},
    )


# ===========================================================================
# 1. Internal-only adapter routes
# ===========================================================================

@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", f"/v1/auth/users/{OWNER}", None),
        ("get", "/v1/auth/users/by-email/user1@example.com", None),
        ("post", "/v1/auth/verification/request", {"email": "user1@example.com"}),
        ("post", "/v1/auth/oauth/callback", {
            "email": "oauth@example.com", "provider": "google", "provider_account_id": "1",
        }),
    ],
)
def test_adapter_routes_refuse_callers_without_the_internal_header(world, method, path, body):
    c = world["client"]
    kwargs = {"json": body} if body is not None else {}
    assert getattr(c, method)(path, **kwargs).status_code == 401
    # A wrong token is as good as none.
    from shared.auth.internal_token import HEADER_NAME

    r = getattr(c, method)(path, headers={HEADER_NAME: "deadbeef"}, **kwargs)
    assert r.status_code == 401
    # A signed-in non-admin is refused too (403: known, not allowed).
    r = getattr(c, method)(path, headers=_bearer(STRANGER), **kwargs)
    assert r.status_code == 403


def test_adapter_routes_work_with_the_internal_header_or_an_admin_session(world):
    c = world["client"]
    r = c.get(f"/v1/auth/users/{OWNER}", headers=_internal_header())
    assert r.status_code == 200 and r.json()["email"] == "user1@example.com"
    r = c.get("/v1/auth/users/by-email/user1@example.com", headers=_internal_header())
    assert r.status_code == 200 and r.json()["id"] == OWNER
    assert c.get("/v1/auth/users/999999", headers=_internal_header()).status_code == 404
    # Admins keep a way to exercise the routes by hand.
    assert c.get(f"/v1/auth/users/{OWNER}", headers=_bearer(ADMIN)).status_code == 200
    r = c.post(
        "/v1/auth/verification/request",
        json={"email": "user1@example.com"},
        headers=_internal_header(),
    )
    assert r.status_code == 200 and r.json().get("token")


def test_internal_token_is_the_documented_hmac_of_auth_secret(world):
    import hashlib
    import hmac

    from shared.auth.internal_token import internal_token, verify_internal_token

    expected = hmac.new(
        os.environ["AUTH_SECRET"].encode(), b"latentlab-internal-v1", hashlib.sha256
    ).hexdigest()
    assert internal_token() == expected
    assert verify_internal_token(expected) and not verify_internal_token(expected[:-1] + "0")
    assert world["main"]._internal_headers() == {"X-Latentlab-Internal": expected}


# ===========================================================================
# 2. file:// links
# ===========================================================================

def test_file_link_on_a_csv_dataset_is_never_served(world):
    ids = world["ids"]
    r = world["client"].get(f"/dataset/{ids['priv']}/content/{ids['passwd_in_csv']}")
    assert r.status_code == 404
    assert b"root:" not in r.content


def test_live_folder_serves_only_files_inside_its_own_tree(world):
    ids = world["ids"]
    c = world["client"]
    r = c.get(f"/dataset/{ids['live']}/content/{ids['inside']}")
    assert r.status_code == 200 and b"inside the dataset tree" in r.content
    r = c.get(f"/dataset/{ids['live']}/content/{ids['outside']}")
    assert r.status_code == 404 and b"root:" not in r.content
    # The download route keeps its own containment check.
    assert c.get(f"/dataset/{ids['live']}/file/{ids['inside']}").status_code == 200
    r = c.get(f"/dataset/{ids['live']}/file/{ids['outside']}")
    assert r.status_code in (403, 404) and b"root:" not in r.content


def test_local_tree_resolution_by_dataset_kind(world):
    main = world["main"]
    csv_ds = types.SimpleNamespace(
        id=1, data_type="csv", source_type=None, folder_path=None, source_url=None, settings={}
    )
    assert main._dataset_local_tree(csv_ds) is None
    live = types.SimpleNamespace(
        id=2, data_type="live_folder", source_type=None, folder_path=world["tree"],
        source_url=None, settings={},
    )
    assert main._dataset_local_tree(live) == os.path.realpath(world["tree"])
    # A v2 dataset is a file source only for folder / git / gdrive.
    v2_push = types.SimpleNamespace(
        id=3, data_type="live_folder", source_type="push", folder_path="/tmp",
        source_url=None, settings={"engine": "v2"},
    )
    assert main._dataset_local_tree(v2_push) is None
    v2_folder = types.SimpleNamespace(
        id=4, data_type="live_folder", source_type="folder", folder_path=None,
        source_url=world["tree"], settings={"engine": "v2"},
    )
    assert main._dataset_local_tree(v2_folder) == os.path.realpath(world["tree"])


# ===========================================================================
# 3. Read gates + owner_email redaction
# ===========================================================================

def test_get_dataset_applies_the_read_gate(world):
    ids = world["ids"]
    c = world["client"]
    _as(world, None)
    assert c.get(f"/dataset/{ids['priv']}").status_code == 401
    _as(world, STRANGER)
    assert c.get(f"/dataset/{ids['priv']}").status_code == 403
    _as(world, OWNER)
    r = c.get(f"/dataset/{ids['priv']}")
    assert r.status_code == 200 and r.json()["owner_email"] == "user1@example.com"
    assert c.get("/dataset/999999").status_code == 404
    # Public datasets open for everyone, including anonymous visitors.
    _as(world, None)
    r = c.get(f"/dataset/{ids['pub']}")
    assert r.status_code == 200 and r.json()["slug"] == "sec-public"


def test_owner_email_is_redacted_for_everyone_but_owner_and_admin(world):
    ids = world["ids"]
    c = world["client"]
    _as(world, None)
    assert c.get(f"/dataset/{ids['pub']}").json()["owner_email"] is None
    assert c.get("/dataset/slug/sec-public").json()["owner_email"] is None
    listed = {d["slug"]: d for d in c.get("/dataset").json()}
    assert "sec-private" not in listed and listed["sec-public"]["owner_email"] is None
    _as(world, STRANGER)
    assert c.get(f"/dataset/{ids['pub']}").json()["owner_email"] is None
    _as(world, ADMIN, role="admin")
    assert c.get(f"/dataset/{ids['pub']}").json()["owner_email"] == "user1@example.com"
    _as(world, OWNER)
    listed = {d["slug"]: d for d in c.get("/dataset").json()}
    assert listed["sec-private"]["owner_email"] == "user1@example.com"
    assert listed["sec-public"]["owner_email"] == "user1@example.com"


def test_progress_topics_keyword_search_and_generate_are_gated(world, monkeypatch):
    import requests

    def _unreachable(*a, **k):
        raise requests.ConnectionError("no processing server in this test")

    monkeypatch.setattr(requests, "get", _unreachable)
    ids = world["ids"]
    c = world["client"]
    _as(world, None)
    assert c.get(f"/dataset/{ids['priv']}/progress").status_code == 401
    assert c.get(f"/dataset/{ids['priv']}/topics").status_code == 401
    assert c.get(f"/dataset/{ids['priv']}/keyword-search?query=apples").status_code == 401
    assert c.post(f"/dataset/{ids['priv']}/generate", json={"prompt": "x"}).status_code == 401
    _as(world, STRANGER)
    assert c.get(f"/dataset/{ids['priv']}/progress").status_code == 403
    assert c.get(f"/dataset/{ids['priv']}/topics").status_code == 403
    assert c.get(f"/dataset/{ids['priv']}/keyword-search?query=apples").status_code == 403
    # Public datasets keep working for anonymous viewers.
    _as(world, None)
    r = c.get(f"/dataset/{ids['pub']}/progress")
    assert r.status_code == 200 and "step" in r.json()
    r = c.get(f"/dataset/{ids['pub']}/keyword-search?query=apples")
    assert r.status_code == 200 and r.json() == {"matching_ids": []}
    assert c.get(f"/dataset/{ids['pub']}/topics").status_code == 200


def test_topic_members_require_read_access_to_the_topics_dataset(world):
    ids = world["ids"]
    c = world["client"]
    _as(world, None)
    assert c.get(f"/topic/{ids['topic']}").status_code == 401
    _as(world, STRANGER)
    assert c.get(f"/topic/{ids['topic']}").status_code == 403
    _as(world, OWNER)
    r = c.get(f"/topic/{ids['topic']}")
    assert r.status_code == 200 and r.json() == []
    assert c.get("/topic/999999").status_code == 404


# ===========================================================================
# 3b. Atlas / thumbnail PNGs: read access or the signed URL
# ===========================================================================

PNG = b"\x89PNG\r\n\x1a\nfake-atlas-bytes"


def _fake_storage(main, monkeypatch, slug):
    def get_file(key):
        if key == f"thumbnails/{slug}/atlas_metadata.json":
            return json.dumps({"atlas_0": {"1.png": {"x": 0, "y": 0, "w": 0.1, "h": 0.1}}}).encode()
        if key in (f"thumbnails/{slug}/atlas_0.png", f"thumbnails/{slug}/1.png"):
            return PNG
        return None

    monkeypatch.setattr(main, "get_file", get_file)
    monkeypatch.setattr(main, "file_exists", lambda key: key == f"thumbnails/{slug}/atlas_0.png")


def test_private_atlas_urls_are_signed_and_the_png_route_honours_them(world, monkeypatch):
    main = world["main"]
    c = world["client"]
    _fake_storage(main, monkeypatch, "sec-private")
    _as(world, OWNER)
    r = c.get("/dataset/sec-private/atlas")
    assert r.status_code == 200, r.text
    url = r.json()["atlases"][0]["url"]
    assert url.startswith("/dataset/sec-private/atlas/atlas_0.png?sig=")
    # deck.gl fetches the tile with no credentials, after useAtlas appended
    # its cache-buster with a second "?".
    _as(world, None)
    assert c.get(url).content == PNG
    assert c.get(f"{url}?v=3&t=1700000000").status_code == 200
    # No signature, a tampered one, or the signature of another dataset: refused.
    assert c.get("/dataset/sec-private/atlas/atlas_0.png").status_code == 401
    assert c.get(url[:-1] + ("0" if url[-1] != "0" else "1")).status_code == 401
    other = main._thumbnail_access_token(world["ids"]["pub"])
    assert c.get(f"/dataset/sec-private/atlas/atlas_0.png?sig={other}").status_code == 401
    # An expired token is refused.
    expired = main._thumbnail_access_token(world["ids"]["priv"], expires_at=int(__import__("time").time()) - 5)
    assert c.get(f"/dataset/sec-private/atlas/atlas_0.png?sig={expired}").status_code == 401
    # A reader with a session needs no signature; a stranger is refused.
    _as(world, OWNER)
    assert c.get("/dataset/sec-private/atlas/atlas_0.png").status_code == 200
    assert c.get("/dataset/sec-private/thumbnail/1.png").content == PNG
    _as(world, STRANGER)
    assert c.get("/dataset/sec-private/atlas/atlas_0.png").status_code == 403
    assert c.get("/dataset/sec-private/thumbnail/1.png").status_code == 403


def test_public_atlas_urls_are_plain_and_open(world, monkeypatch):
    main = world["main"]
    c = world["client"]
    _fake_storage(main, monkeypatch, "sec-public")
    _as(world, None)
    r = c.get("/dataset/sec-public/atlas")
    assert r.status_code == 200
    url = r.json()["atlases"][0]["url"]
    assert url == "/dataset/sec-public/atlas/atlas_0.png"
    assert c.get(url).content == PNG
    assert c.get("/dataset/sec-public/thumbnail/1.png").content == PNG


# ===========================================================================
# 4. Slugs
# ===========================================================================

@pytest.mark.parametrize("slug", ["Bad_Slug", "ab", "-starts-with-dash", "has space", "x" * 102, "ünïcode"])
def test_malformed_slugs_are_422_before_any_storage_write(world, slug):
    before = set(world["blobs"])
    r = world["client"].post("/upload/sheet", json=_sheet_body(slug))
    assert r.status_code == 422, r.text
    assert set(world["blobs"]) == before
    r = _folder_post(world, slug)
    assert r.status_code == 422
    assert set(world["blobs"]) == before


def test_taken_slug_is_409_before_any_storage_write(world):
    before = set(world["blobs"])
    r = world["client"].post("/upload/sheet", json=_sheet_body("sec-public"))
    assert r.status_code == 409 and r.json() == {"detail": "slug already exists"}
    assert set(world["blobs"]) == before
    r = _folder_post(world, "sec-public")
    assert r.status_code == 409 and r.json() == {"detail": "slug already exists"}
    assert set(world["blobs"]) == before


def test_sheet_upload_returns_the_final_slug_and_id(world):
    from shared.database import Dataset

    r = world["client"].post("/upload/sheet", json=_sheet_body("fresh-sheet-slug"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "success" and body["slug"] == "fresh-sheet-slug"
    assert body["engine"] == "legacy"
    assert "data/fresh-sheet-slug/converted_data.csv" in world["blobs"]
    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.slug == "fresh-sheet-slug").one()
        assert ds.id == body["dataset_id"]
    # The same slug a second time is now taken.
    assert world["client"].post("/upload/sheet", json=_sheet_body("fresh-sheet-slug")).status_code == 409


def test_generated_slugs_pass_the_validator_and_come_from_secrets(world, monkeypatch):
    from utils import slug_generator

    main = world["main"]
    draws = []
    real_choice = slug_generator.secrets.choice

    def recording_choice(seq):
        draws.append(seq)
        return real_choice(seq)

    monkeypatch.setattr(slug_generator.secrets, "choice", recording_choice)
    slugs = {slug_generator.generate_dataset_slug() for _ in range(200)}
    assert len(slugs) == 200
    for slug in slugs:
        assert main.SLUG_PATTERN.match(slug), slug
        tail = slug.rsplit("-", 1)[1]
        assert len(tail) == slug_generator.RANDOM_SLUG_CHARS
        assert set(tail) <= set(slug_generator.RANDOM_SLUG_ALPHABET)
    assert len(draws) == 200 * (2 + slug_generator.RANDOM_SLUG_CHARS)
    assert slug_generator.RANDOM_SLUG_CHARS * 5 >= 48  # bits of entropy
    assert not hasattr(slug_generator, "random")


def test_model_declares_the_unique_slug_index_the_migration_creates(world):
    from shared.database.database import Dataset

    names = {ix.name: ix for ix in Dataset.__table__.indexes}
    assert names["uq_dataset_slug"].unique
    assert [c.name for c in names["uq_dataset_slug"].columns] == ["slug"]
    mig = open(os.path.join(REPO, "sql/migrations/versions/b7c8d9e0f1a2_unique_dataset_slug.py")).read()
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_dataset_slug ON dataset (slug)" in mig
    assert 'down_revision: Union[str, None] = "a5b6c7d8e9f0"' in mig
    # The unique index is live on the test database too.
    from sqlalchemy.exc import IntegrityError
    from shared.database import Dataset as DatasetRow

    with world["S"]() as s:
        s.add(DatasetRow(
            name="dup", slug="sec-public", description="d", owner_id="1",
            owner_email="x@example.com", public=False, data_type="csv",
        ))
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()


# ===========================================================================
# 5. Rate limits + registration toggle
# ===========================================================================

def test_login_is_rate_limited_per_ip(world):
    c = world["client"]
    body = {"email": "nobody@example.com", "password": "wrong-password-1"}
    for _ in range(10):
        assert c.post("/v1/auth/login", json=body).status_code == 401
    r = c.post("/v1/auth/login", json=body)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    # /token shares the login budget; another address has its own.
    assert c.post("/v1/auth/token", json=body).status_code == 429
    r = c.post("/v1/auth/login", json=body, headers={"X-Forwarded-For": "203.0.113.77"})
    assert r.status_code == 401


def test_telemetry_ingest_is_rate_limited(world):
    c = world["client"]
    batch = {"visitor_id": "v1", "kiosk_mode": "chat", "consent_tier": "none", "events": []}
    for _ in range(60):
        assert c.post("/telemetry-events", json=batch).status_code == 204
    assert c.post("/telemetry-events", json=batch).status_code == 429


def test_registration_toggle(world, monkeypatch):
    c = world["client"]
    assert c.get("/v1/app").json()["allow_registration"] is True
    monkeypatch.setenv("LATENTLAB_ALLOW_REGISTRATION", "false")
    assert c.get("/v1/app").json()["allow_registration"] is False
    r = c.post("/v1/auth/register", json={"email": "new@example.com", "password": "Longenough1"})
    assert r.status_code == 403
    monkeypatch.delenv("LATENTLAB_ALLOW_REGISTRATION")
    r = c.post("/v1/auth/register", json={"email": "new@example.com", "password": "Longenough1"})
    assert r.status_code == 201, r.text


def test_device_start_sweeps_stale_rows(world):
    from shared.database.models.auth import DeviceCode

    now = _dt.datetime.utcnow()
    with world["S"]() as s:
        s.add_all([
            DeviceCode(device_code="stale-device-code-1", user_code="STAL-0001", status="expired",
                       expires_at=now - _dt.timedelta(days=2)),
            DeviceCode(device_code="recent-device-code-1", user_code="RECN-0001", status="pending",
                       expires_at=now - _dt.timedelta(hours=1)),
        ])
        s.commit()
    r = world["client"].post("/v1/auth/device/start", json={"client_name": "sweep-test"})
    assert r.status_code == 200, r.text
    with world["S"]() as s:
        codes = {row.device_code for row in s.query(DeviceCode).all()}
    assert "stale-device-code-1" not in codes
    assert "recent-device-code-1" in codes and r.json()["device_code"] in codes


# ===========================================================================
# 6. Admin / signed-in gates
# ===========================================================================

def test_system_settings_is_admin_only(world):
    c = world["client"]
    _as(world, None)
    assert c.get("/system-settings").status_code == 401
    _as(world, OWNER)
    assert c.get("/system-settings").status_code == 403
    _as(world, ADMIN, role="admin")
    r = c.get("/system-settings")
    assert r.status_code == 200, r.text
    assert "embedding_model" in r.json()


def test_live_folders_need_a_session_and_root_changes_an_admin(world):
    c = world["client"]
    _as(world, None)
    assert c.get("/live-folders").status_code == 401
    _as(world, OWNER)
    assert c.get("/live-folders").status_code == 200
    assert c.patch("/live-folders/root", json={"path": world["tree"]}).status_code == 403
    _as(world, ADMIN, role="admin")
    assert c.patch("/live-folders/root", json={"path": world["tree"]}).status_code not in (401, 403)


def test_ollama_pull_is_admin_only(world, monkeypatch):
    import requests

    c = world["client"]
    _as(world, OWNER)
    assert c.post("/ollama/pull", json={"name": "llama3"}).status_code == 403
    _as(world, ADMIN, role="admin")
    monkeypatch.setattr(
        requests, "post",
        lambda *a, **k: types.SimpleNamespace(status_code=200, json=lambda: {"status": "success"}, text=""),
    )
    r = c.post("/ollama/pull", json={"name": "llama3"})
    assert r.status_code == 200 and r.json()["name"] == "llama3"


# ===========================================================================
# 7. Google Drive OAuth callback
# ===========================================================================

def test_gdrive_callback_never_posts_to_a_wildcard_origin(world, monkeypatch):
    c = world["client"]
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("NEXTAUTH_URL", raising=False)
    r = c.get("/v1/auth/gdrive/callback?error=access_denied")
    assert r.status_code == 503 and "PUBLIC_BASE_URL" in r.json()["detail"]
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://maps.example/api")
    r = c.get("/v1/auth/gdrive/callback?error=access_denied")
    assert r.status_code == 200
    assert 'postMessage(msg, "https://maps.example")' in r.text and '"*"' not in r.text


def test_gdrive_callback_requires_the_state_tokens_purpose(world, monkeypatch):
    import jwt as pyjwt

    c = world["client"]
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://maps.example")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "sec")
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "https://maps.example/api/v1/auth/gdrive/callback")
    gdrive = sys.modules["api.v1.auth.gdrive"]
    exchanged = []

    def _no_google(*a, **k):
        exchanged.append(a)
        raise RuntimeError("offline")

    monkeypatch.setattr(gdrive.requests, "post", _no_google)
    exp = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=5)
    # A session-shaped token signed with the same secret is not a Drive state.
    session_jwt = pyjwt.encode({"sub": "1", "exp": exp}, os.environ["AUTH_SECRET"], algorithm="HS256")
    r = c.get(f"/v1/auth/gdrive/callback?code=abc&state={session_jwt}")
    assert r.status_code == 200 and "invalid state" in r.text and not exchanged
    state = pyjwt.encode(
        {"sub": "1", "exp": exp, "purpose": "gdrive_oauth"}, os.environ["AUTH_SECRET"], algorithm="HS256"
    )
    r = c.get(f"/v1/auth/gdrive/callback?code=abc&state={state}")
    assert r.status_code == 200 and "token exchange failed" in r.text and exchanged


# ===========================================================================
# 8. Dead doors removed; /upload/folder hardening
# ===========================================================================

def test_dead_doors_are_gone(world):
    c = world["client"]
    assert c.post("/upload/folder_path", data={"folder_path": "/", "name": "x", "slug": "abc",
                                               "description": "d", "public": "false",
                                               "topics": []}).status_code in (404, 405)
    assert c.post("/email-to-notion", json={"email": "a@b.co", "time": "x", "timezone": "y"}).status_code in (404, 405)
    assert not any(m.lower().startswith("notion") for m in sys.modules if "notion_client" in m)


def test_folder_upload_keys_on_the_base_name_and_caps_file_size(world, monkeypatch):
    r = _folder_post(world, "folder-basename-ok", filename="../../evil.txt")
    assert r.status_code == 201, r.text
    assert "data/folder-basename-ok/content/evil.txt" in world["blobs"]
    assert not any(".." in key for key in world["blobs"])
    monkeypatch.setenv("LATENTLAB_MAX_UPLOAD_BYTES", "5")
    before = set(world["blobs"])
    r = _folder_post(world, "folder-too-big", content=b"more than five bytes")
    assert r.status_code == 413, r.text
    assert set(world["blobs"]) == before


# ===========================================================================
# 9 / 10. Generic error details; internal header on control calls
# ===========================================================================

def test_health_hides_the_database_error(world, monkeypatch):
    main = world["main"]

    class _BrokenSession:
        def execute(self, *a, **k):
            raise RuntimeError("password authentication failed for user postgres at 10.1.2.3")

    def _broken():
        yield _BrokenSession()

    main.app.dependency_overrides[main.get_database] = _broken
    try:
        r = world["client"].get("/health")
    finally:
        main.app.dependency_overrides.pop(main.get_database, None)
        # Restore the module's SQLite override.
        world["main"].app.dependency_overrides[main.get_database] = _sqlite_override(world)
    assert r.status_code == 503
    assert r.json() == {"status": "error", "db": "unavailable"}


def _sqlite_override(world):
    S = world["S"]

    def _sqlite_database():
        db = S(expire_on_commit=False)
        try:
            yield db
        finally:
            db.close()

    return _sqlite_database


def test_sync_now_carries_the_internal_header(world, monkeypatch):
    import requests

    from shared.auth.internal_token import HEADER_NAME, internal_token

    captured = {}

    def _capture(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        return types.SimpleNamespace(status_code=200, json=lambda: {})

    monkeypatch.setattr(requests, "post", _capture)
    r = world["client"].post(f"/dataset/{world['ids']['git']}/sync-now")
    assert r.status_code == 200, r.text
    assert captured["url"].endswith(f"/sync-now/{world['ids']['git']}")
    assert captured["headers"] == {HEADER_NAME: internal_token()}


def test_no_handler_echoes_the_exception_text_in_a_500(world):
    """Static pin: a 5xx detail never interpolates the caught exception."""
    src = open(os.path.join(REPO, "app_server", "main.py")).read()
    offenders = [
        line.strip()
        for line in src.splitlines()
        if re.search(r'status_code=5\d\d.*detail=f".*\{(?:str\()?(?:e|exc)\)?\}', line)
    ]
    assert offenders == [], offenders


# ===========================================================================
# 3c. Stored content files (ADR-083): a folder dataset's uploaded files are
# served by the app server under the dataset's access rules, never fetched
# from the bucket by URL.
# ===========================================================================

PDF = b"%PDF-1.4 fake report bytes"
STORED = {
    "data/sec-private/content/report.pdf": PDF,
    "data/sec-private/content/notes.txt": b"plain notes",
    "data/sec-private/content/page.html": b"<script>alert(1)</script>",
    "data/sec-private/content/a b.csv": b"a,b\n1,2\n",
    "data/sec-private/content/blob.latentlab": b"\x00\x01",
    "data/sec-public/content/report.pdf": PDF,
}


def _content_store(monkeypatch, world):
    monkeypatch.setattr(world["main"], "get_file", lambda key: STORED.get(key))
    monkeypatch.setattr(world["main"], "file_exists", lambda key: key in STORED)


def test_public_dataset_files_open_for_anyone_inline_when_safe(world, monkeypatch):
    _content_store(monkeypatch, world)
    c = world["client"]
    _as(world, None)
    r = c.get("/dataset/sec-public/files/report.pdf")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.headers["content-disposition"].startswith('inline; filename="report.pdf"')
    assert r.headers["cache-control"] == "public, max-age=3600"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/dataset/sec-public/files/missing.pdf").status_code == 404
    assert c.get("/dataset/no-such-dataset/files/report.pdf").status_code == 404


def test_private_dataset_files_need_read_access_or_the_signed_capability(world, monkeypatch):
    _content_store(monkeypatch, world)
    main, c = world["main"], world["client"]
    _as(world, None)
    assert c.get("/dataset/sec-private/files/report.pdf").status_code == 401
    _as(world, STRANGER)
    assert c.get("/dataset/sec-private/files/report.pdf").status_code == 403
    _as(world, OWNER)
    r = c.get("/dataset/sec-private/files/report.pdf")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["cache-control"] == "private, max-age=3600"
    _as(world, ADMIN, role="admin")
    assert c.get("/dataset/sec-private/files/report.pdf").status_code == 200
    # the capability the gated /atlas route hands out opens the files too …
    _as(world, None)
    sig = main._thumbnail_access_token(world["ids"]["priv"])
    assert c.get(f"/dataset/sec-private/files/report.pdf?sig={sig}").status_code == 200
    # … but only this dataset's
    other = main._thumbnail_access_token(world["ids"]["pub"])
    assert c.get(f"/dataset/sec-private/files/report.pdf?sig={other}").status_code == 401


def test_file_names_are_one_flat_segment(world, monkeypatch):
    _content_store(monkeypatch, world)
    c = world["client"]
    # (a literal ".." never reaches the route: the client collapses it away)
    for bad in ("%2e%2e", "a%2Fb.pdf", "a%5Cb.pdf", "%00", "%0a"):
        r = c.get(f"/dataset/sec-public/files/{bad}")
        assert r.status_code == 404, bad
    # a name with a space round-trips through its encoding
    assert c.get("/dataset/sec-private/files/a%20b.csv").content == b"a,b\n1,2\n"


def test_active_content_and_unknown_types_come_down_as_attachments(world, monkeypatch):
    _content_store(monkeypatch, world)
    c = world["client"]
    html = c.get("/dataset/sec-private/files/page.html")
    assert html.status_code == 200
    assert html.headers["content-disposition"].startswith("attachment;")
    assert html.headers["x-content-type-options"] == "nosniff"
    unknown = c.get("/dataset/sec-private/files/blob.latentlab")
    assert unknown.headers["content-disposition"].startswith("attachment;")
    assert unknown.headers["content-type"].startswith("application/octet-stream")
    text = c.get("/dataset/sec-private/files/notes.txt")
    assert text.headers["content-disposition"].startswith("inline;")
    assert text.headers["content-type"].startswith("text/plain")


def _stored_objects(world):
    """Objects of the private dataset whose links name stored files in the
    two shapes, one external link, and one naming ANOTHER dataset's files."""
    from shared.database import Object

    with world["S"]() as s:
        rows = [
            Object(title="report", text="t", embedding=[0.0, 0.0], dataset_id=world["ids"]["priv"],
                   link="/dataset/sec-private/files/report.pdf"),
            Object(title="notes", text="t", embedding=[0.0, 0.0], dataset_id=world["ids"]["priv"],
                   link="http://object-store:9000/test-bucket/data/sec-private/content/notes.txt"),
            Object(title="elsewhere", text="t", embedding=[0.0, 0.0], dataset_id=world["ids"]["priv"],
                   link="https://example.com/paper.pdf"),
            Object(title="other", text="t", embedding=[0.0, 0.0], dataset_id=world["ids"]["priv"],
                   link="http://object-store:9000/test-bucket/data/sec-public/content/report.pdf"),
        ]
        s.add_all(rows)
        s.commit()
        return {r.title: r.id for r in rows}


def test_object_detail_hands_the_browser_the_api_path_not_the_bucket(world, monkeypatch):
    _content_store(monkeypatch, world)
    ids = _stored_objects(world)
    c = world["client"]
    _as(world, OWNER)
    assert c.get(f"/object/{ids['report']}").json()["link"] == "/dataset/sec-private/files/report.pdf"
    # a row ingested before ADR-083 still carries the bucket URL: rewritten on the way out
    assert c.get(f"/object/{ids['notes']}").json()["link"] == "/dataset/sec-private/files/notes.txt"
    # an external link is data and stays as it is
    assert c.get(f"/object/{ids['elsewhere']}").json()["link"] == "https://example.com/paper.pdf"


def test_content_route_serves_own_files_from_storage_and_redirects_only_external_links(world, monkeypatch):
    _content_store(monkeypatch, world)
    ids = _stored_objects(world)
    c = world["client"]
    priv = world["ids"]["priv"]
    _as(world, OWNER)
    r = c.get(f"/dataset/{priv}/content/{ids['report']}")
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["cache-control"] == "private, max-age=3600"
    # the legacy bucket URL is not redirected to (the bucket is private): the bytes come from storage
    r = c.get(f"/dataset/{priv}/content/{ids['notes']}", follow_redirects=False)
    assert r.status_code == 200 and r.content == b"plain notes"
    r = c.get(f"/dataset/{priv}/content/{ids['elsewhere']}", follow_redirects=False)
    assert r.status_code in (302, 307) and r.headers["location"] == "https://example.com/paper.pdf"
    # a link naming another dataset's stored file is data, not a file this dataset may serve
    r = c.get(f"/dataset/{priv}/content/{ids['other']}", follow_redirects=False)
    assert r.status_code == 404
    _as(world, STRANGER)
    assert c.get(f"/dataset/{priv}/content/{ids['report']}").status_code == 403

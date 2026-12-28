"""P0 endpoint authorization + v2 upload branch, tested against the REAL app.

Imports the actual FastAPI application (app_server/main.py) with heavy,
auth-irrelevant libraries stubbed (torch/transformers/PIL/playwright/lap/
notion — none participate in authorization), backed by a dedicated scratch
Postgres carrying the full legacy schema + the v2 schema. Requests go
through FastAPI's TestClient with real NextAuth-compatible JWTs, so the
route wiring, dependency resolution, guard logic, and serializer all run
exactly as shipped.

Justified proxies (each scoped and stated):
- Heavy ML/browser libs are stubbed — endpoints under test never touch
  them; two compute endpoints (lapjv, manipulate) therefore only assert
  the AUTH outcome (401/403 vs not) rather than compute results.
- No object store: the storage SDK is importable but unused — only
  endpoints that don't touch object storage assert success bodies.

Requires TEST_DATABASE_URL (pgvector Postgres with CREATE DATABASE).
"""

import datetime
import importlib
import os
import sys
import types

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO)

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

SCRATCH_DB = "latentlab_appserver_test"
AUTH_SECRET = os.environ.setdefault(
    "AUTH_SECRET", "appserver-suite-secret-0123456789abcdef0123456789abcdef"
)


def _scratch_url():
    base, _, _db = (TEST_DB_URL or "").rpartition("/")
    return f"{base}/{SCRATCH_DB}"


# ─────────────────────────────────────────────────────────────────────
# Stub machinery for heavy, auth-irrelevant imports
# ─────────────────────────────────────────────────────────────────────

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
    "torch",
    "torch.nn",
    "torch.nn.functional",
    "transformers",
    "PIL",
    "PIL.Image",
    "playwright",
    "playwright.async_api",
    "lap",
    "notion_client",
]


def _install_stubs():
    for name in _STUB_NAMES:
        if name not in sys.modules:
            sys.modules[name] = _permissive_module(name)
    # Parented attributes some import styles rely on.
    sys.modules["torch"].nn = sys.modules["torch.nn"]
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
    # scipy's array-API compat probes `issubclass(x, torch.Tensor)` whenever
    # a module named torch is importable — it needs a real class, and a
    # version string some probes read.
    sys.modules["torch"].Tensor = type("Tensor", (), {})
    sys.modules["torch"].__version__ = "0.0.0-stub"


def _mint_session_jwt(user_id: int, email: str) -> str:
    import jwt as pyjwt

    return pyjwt.encode(
        {
            "sub": str(user_id),
            "email": email,
            "name": email.split("@")[0],
            "exp": datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(hours=1),
        },
        AUTH_SECRET,
        algorithm="HS256",
    )


# ─────────────────────────────────────────────────────────────────────
# The world: scratch DB + real app + seeded users/datasets
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def world():
    import sqlalchemy as sa
    from sqlalchemy.orm import sessionmaker

    # 1. Scratch database.
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
        conn.execute(sa.text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    admin.dispose()

    # 2. Environment the app resolves at import/request time.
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
            "STORAGE_HOST": "localhost:59999",  # never contacted by tested paths
            "MINIO_ROOT_USER": "x",
            "MINIO_ROOT_PASSWORD": "x",
            "EMBEDDING_PROVIDER": "openai",
            "EMBEDDING_MODEL": "fake-embed-model",
            "OPENAI_API_KEY": "sk-test-not-real",
        }
    )

    scratch = sa.create_engine(_scratch_url())
    with scratch.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))

    # 3. Import schema bases (legacy import binds its own engine to whatever
    #    env says — we repoint its SessionLocal at the scratch engine below).
    _install_stubs()
    from shared.database.database import Base
    import shared.database.database as legacy_db
    from shared.database.v2.models import V2Base

    Base.metadata.create_all(scratch)
    V2Base.metadata.create_all(scratch)

    S = sessionmaker(bind=scratch, expire_on_commit=False)
    old_session_local = legacy_db.SessionLocal
    legacy_db.SessionLocal = S  # get_database() reads this at call time

    # 4. Import the real app (app_server/main.py imports as top-level
    #    modules from its own directory).
    for mod in list(sys.modules):
        if mod == "utils" or mod.startswith("utils.") or mod == "format" or mod.startswith("format."):
            del sys.modules[mod]
    sys.path = [p for p in sys.path if "processing_server" not in p]
    sys.path.insert(0, os.path.join(REPO, "app_server"))

    main = importlib.import_module("main")

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)

    # 5. Seed users + datasets.
    from shared.database.models.auth import User
    from shared.database.database import (
        Dataset,
        Reducer,
        Topic,
        reducer_association_table,
    )

    with S() as s:
        u1 = User(email="owner@example.com", settings={})
        u2 = User(email="stranger@example.com", settings={})
        u3 = User(email="admin@example.com", settings={}, role="admin")
        s.add_all([u1, u2, u3])
        s.flush()

        priv = Dataset(
            name="private-ds",
            slug="priv",
            description="d",
            owner_id=str(u1.id),
            owner_email=u1.email,
            public=False,
            data_type="csv",
            status="complete",
            webhook_secret="whsec_should_never_leak",
            settings={"topic_mode": "top_down", "openai_api_key": "sk-user-leak"},
        )
        pub = Dataset(
            name="public-ds",
            slug="pub",
            description="d",
            owner_id=str(u1.id),
            owner_email=u1.email,
            public=True,
            data_type="csv",
            status="complete",
        )
        s.add_all([priv, pub])
        s.flush()

        reducer = Reducer()
        s.add(reducer)
        s.flush()
        s.execute(
            reducer_association_table.insert().values(
                dataset_id=priv.id, reducer_id=reducer.id
            )
        )
        topic = Topic(dataset_id=priv.id, text="secret topic")
        s.add(topic)
        s.commit()
        ctx = {
            "S": S,
            "client": client,
            "u1": {"id": u1.id, "email": u1.email},
            "u2": {"id": u2.id, "email": u2.email},
            "admin": {"id": u3.id, "email": u3.email},
            "priv_id": priv.id,
            "pub_id": pub.id,
            "topic_id": topic.id,
            "reducer_id": reducer.id,
        }

    yield ctx

    legacy_db.SessionLocal = old_session_local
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


def _h(world, who):
    token = _mint_session_jwt(world[who]["id"], world[who]["email"])
    return {"Authorization": f"Bearer {token}"}


# ─────────────────────────────────────────────────────────────────────
# Dataset listing
# ─────────────────────────────────────────────────────────────────────

def test_dataset_list_is_public_for_anonymous_and_filters_by_owner(world):
    """Anyone landing on /app sees every public dataset without signing in
    (the home screen renders this list); private rows need a session, and
    only their owner's. An ownerless legacy row is listed for admins only."""
    c = world["client"]
    from shared.database.database import Dataset

    with world["S"]() as s:
        # owner_id is NOT NULL; the legacy "ownerless" shape is an empty string.
        s.add(Dataset(name="orphan", slug="orphan", description="d", owner_id="",
                      owner_email="", public=False, data_type="csv", status="complete"))
        s.commit()

    r0 = c.get("/dataset")
    assert r0.status_code == 200
    slugs0 = {d["slug"] for d in r0.json()}
    assert "pub" in slugs0
    assert not ({"priv", "orphan"} & slugs0)
    for row in r0.json():
        for key in ("api_key", "password", "webhook_secret", "auth_secret_ciphertext"):
            assert key not in row, (row["slug"], key)

    r1 = c.get("/dataset", headers=_h(world, "u1"))
    assert r1.status_code == 200
    slugs1 = {d["slug"] for d in r1.json()}
    assert {"priv", "pub"} <= slugs1

    r2 = c.get("/dataset", headers=_h(world, "u2"))
    assert r2.status_code == 200
    slugs2 = {d["slug"] for d in r2.json()}
    assert "pub" in slugs2 and "priv" not in slugs2
    assert "orphan" not in slugs1 and "orphan" not in slugs2

    r3 = c.get("/dataset", headers=_h(world, "admin"))
    assert r3.status_code == 200
    slugs3 = {d["slug"] for d in r3.json()}
    assert "orphan" in slugs3 and "priv" not in slugs3


# ─────────────────────────────────────────────────────────────────────
# Publishing is admin-only
# ─────────────────────────────────────────────────────────────────────

def test_visibility_publish_is_admin_only(world):
    c = world["client"]
    priv, pub = world["priv_id"], world["pub_id"]

    def patch(ds_id, public, who=None):
        headers = _h(world, who) if who else {}
        return c.patch(f"/dataset/{ds_id}/visibility", json={"public": public}, headers=headers)

    assert patch(priv, True).status_code == 401
    # The owner may not publish ...
    assert patch(priv, True, "u1").status_code == 403
    # ... and a stranger may do neither.
    assert patch(pub, False, "u2").status_code == 403
    # An admin may publish anyone's dataset and unpublish it again.
    assert patch(priv, True, "admin").json() == {"id": priv, "public": True}
    assert patch(priv, False, "admin").json() == {"id": priv, "public": False}
    # The owner may unpublish their own dataset.
    assert patch(pub, False, "u1").json() == {"id": pub, "public": False}
    assert patch(pub, True, "admin").json() == {"id": pub, "public": True}


def test_upload_is_private_unless_an_admin_publishes(world):
    body = {
        "description": "d",
        "public": True,
        "topics": [],
        "csv_string": "Title,Description\nA,first row of text\nB,second row of text\n",
        "field_map": {"title": "Title", "text": "Description"},
        "settings": {"engine": "v2"},
    }
    c = world["client"]
    r = c.post("/upload/sheet", json={**body, "name": "u-pub", "slug": "u-pub"},
               headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    r = c.post("/upload/sheet", json={**body, "name": "a-pub", "slug": "a-pub"},
               headers=_h(world, "admin"))
    assert r.status_code == 200, r.text

    from shared.database.database import Dataset

    with world["S"]() as s:
        assert s.query(Dataset).filter(Dataset.slug == "u-pub").one().public is False
        assert s.query(Dataset).filter(Dataset.slug == "a-pub").one().public is True


def test_dataset_list_rows_carry_no_secrets(world):
    rows = world["client"].get("/dataset", headers=_h(world, "u1")).json()
    for row in rows:
        for key in ("api_key", "password", "webhook_secret", "auth_secret_ciphertext"):
            assert key not in row
        if isinstance(row.get("settings"), dict):
            assert "openai_api_key" not in row["settings"]


# ─────────────────────────────────────────────────────────────────────
# Slug reads: public-or-owner
# ─────────────────────────────────────────────────────────────────────

SLUG_READS = ["", "/data", "/data/bounds", "/topics", "/metadata"]


@pytest.mark.parametrize("suffix", SLUG_READS)
def test_private_slug_reads_deny_anonymous(world, suffix):
    assert world["client"].get(f"/dataset/slug/priv{suffix}").status_code == 401


@pytest.mark.parametrize("suffix", SLUG_READS)
def test_private_slug_reads_deny_strangers(world, suffix):
    r = world["client"].get(f"/dataset/slug/priv{suffix}", headers=_h(world, "u2"))
    assert r.status_code == 403


@pytest.mark.parametrize("suffix", SLUG_READS)
def test_private_slug_reads_allow_owner(world, suffix):
    r = world["client"].get(f"/dataset/slug/priv{suffix}", headers=_h(world, "u1"))
    assert r.status_code == 200


@pytest.mark.parametrize("suffix", SLUG_READS)
def test_public_slug_reads_allow_anonymous(world, suffix):
    r = world["client"].get(f"/dataset/slug/pub{suffix}")
    assert r.status_code == 200


def test_slug_read_body_is_hardened(world):
    body = (
        world["client"].get("/dataset/slug/priv", headers=_h(world, "u1")).json()
    )
    for key in ("api_key", "password", "webhook_secret", "auth_secret_ciphertext"):
        assert key not in body
    assert body["settings"]["topic_mode"] == "top_down"
    assert "openai_api_key" not in body["settings"]


def test_unknown_slug_is_404_not_500(world):
    assert world["client"].get("/dataset/slug/no-such").status_code == 404


# ─────────────────────────────────────────────────────────────────────
# Owner-only mutations
# ─────────────────────────────────────────────────────────────────────

def test_settings_get_and_patch_are_owner_only(world):
    c, priv = world["client"], world["priv_id"]
    assert c.get(f"/dataset/{priv}/settings").status_code == 401
    assert (
        c.get(f"/dataset/{priv}/settings", headers=_h(world, "u2")).status_code == 403
    )
    r = c.get(f"/dataset/{priv}/settings", headers=_h(world, "u1"))
    assert r.status_code == 200

    assert (
        c.patch(f"/dataset/{priv}/settings", json={"topic_mode": "bottom_up"})
        .status_code
        == 401
    )
    assert (
        c.patch(
            f"/dataset/{priv}/settings",
            json={"topic_mode": "bottom_up"},
            headers=_h(world, "u2"),
        ).status_code
        == 403
    )
    r = c.patch(
        f"/dataset/{priv}/settings",
        json={"topic_mode": "bottom_up"},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200
    assert r.json()["settings"]["topic_mode"] == "bottom_up"


def test_reprocess_is_owner_only(world):
    c, priv = world["client"], world["priv_id"]
    assert c.post(f"/dataset/{priv}/reprocess").status_code == 401
    assert (
        c.post(f"/dataset/{priv}/reprocess", headers=_h(world, "u2")).status_code
        == 403
    )
    r = c.post(f"/dataset/{priv}/reprocess", headers=_h(world, "u1"))
    assert r.status_code == 200
    with world["S"]() as s:
        from shared.database.database import Dataset

        assert s.get(Dataset, priv).status == "pending"
        # Restore for later tests.
        s.get(Dataset, priv).status = "complete"
        s.commit()


def test_rename_is_owner_only_validates_and_keeps_slug(world):
    c, pub = world["client"], world["pub_id"]
    body = {"name": "Renamed public"}
    # Public visibility grants reads, never the rename.
    assert c.patch(f"/dataset/{pub}/name", json=body).status_code == 401
    assert (
        c.patch(f"/dataset/{pub}/name", json=body, headers=_h(world, "u2")).status_code
        == 403
    )
    # Trimmed + internal whitespace collapsed; slug untouched.
    r = c.patch(
        f"/dataset/{pub}/name",
        json={"name": "  Renamed   public  "},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200
    assert r.json() == {"id": pub, "name": "Renamed public", "slug": "pub"}
    # Every surface reads the name off the record: the slug read and the
    # list both carry the new name at the old URL.
    assert c.get("/dataset/slug/pub").json()["name"] == "Renamed public"
    listed = {d["id"]: d for d in c.get("/dataset", headers=_h(world, "u1")).json()}
    assert listed[pub]["name"] == "Renamed public"
    assert listed[pub]["slug"] == "pub"
    # Validation: empty / whitespace-only and over-long names are rejected.
    for bad in ("", "   "):
        assert (
            c.patch(f"/dataset/{pub}/name", json={"name": bad}, headers=_h(world, "u1"))
            .status_code
            == 422
        )
    assert (
        c.patch(
            f"/dataset/{pub}/name", json={"name": "x" * 256}, headers=_h(world, "u1")
        ).status_code
        == 422
    )
    assert c.patch(f"/dataset/{pub}/name", json={}, headers=_h(world, "u1")).status_code == 422
    assert c.patch(f"/dataset/999999/name", json=body, headers=_h(world, "u1")).status_code == 404
    with world["S"]() as s:
        from shared.database.database import Dataset

        assert s.get(Dataset, pub).name == "Renamed public"
        # Restore for later tests.
        s.get(Dataset, pub).name = "public-ds"
        s.commit()


# ─────────────────────────────────────────────────────────────────────
# Dataset-scoped reads/compute
# ─────────────────────────────────────────────────────────────────────

def test_cluster_labels_and_reducer_are_dataset_scoped(world):
    c, priv = world["client"], world["priv_id"]
    assert c.get(f"/dataset/{priv}/cluster-labels").status_code == 401
    assert (
        c.get(f"/dataset/{priv}/cluster-labels", headers=_h(world, "u2")).status_code
        == 403
    )
    r = c.get(f"/dataset/{priv}/cluster-labels", headers=_h(world, "u1"))
    assert r.status_code == 200 and r.json() == []

    assert c.get(f"/dataset/{priv}/reducer").status_code == 401
    r = c.get(f"/dataset/{priv}/reducer", headers=_h(world, "u1"))
    assert r.status_code == 200 and r.json() == world["reducer_id"]


def test_timeseries_and_manipulate_deny_unauthorized(world):
    c, priv = world["client"], world["priv_id"]
    assert c.get(f"/timeseries/{priv}?y_axis=x").status_code == 401
    assert (
        c.get(f"/timeseries/{priv}?y_axis=x", headers=_h(world, "u2")).status_code
        == 403
    )
    assert c.post(f"/manipulate/{priv}?word_for_x_axis=a").status_code == 401
    assert (
        c.post(
            f"/manipulate/{priv}?word_for_x_axis=a", headers=_h(world, "u2")
        ).status_code
        == 403
    )
    # Owner success paths hit the embedding provider — out of scope here
    # (provider behavior, unchanged by this branch).


def test_lapjv_and_grid_assignment_scoped_by_dataset(world):
    c, priv, pub = world["client"], world["priv_id"], world["pub_id"]
    body = {
        "curr_positions": [[0.0, 0.0], [1.0, 1.0]],
        "n": 4,
        "old_x_center": 0.0,
        "old_y_center": 0.0,
    }
    assert c.post(f"/dataset/{priv}/lapjv", json=body).status_code == 401
    assert (
        c.post(f"/dataset/{priv}/lapjv", json=body, headers=_h(world, "u2"))
        .status_code
        == 403
    )
    # Public dataset: anonymous passes AUTH (compute itself uses the stubbed
    # lap library, so only the auth outcome is asserted).
    r = c.post(f"/dataset/{pub}/lapjv", json=body)
    assert r.status_code not in (401, 403)

    grid_body = {
        "dataset_ids": [priv],
        "branching_factor": 2,
        "leaves_depth": 1,
        "target_dataset_id": priv,
        "removed_topics": [],
        "added_topics": {},
    }
    assert (
        c.post(f"/dataset/{priv}/grid-topic-assignment", json=grid_body).status_code
        == 401
    )
    assert (
        c.post(
            f"/dataset/{priv}/grid-topic-assignment",
            json=grid_body,
            headers=_h(world, "u2"),
        ).status_code
        == 403
    )


def test_all_topic_project_ids_checks_every_touched_dataset(world):
    c = world["client"]
    body = {"topic_ids": [world["topic_id"]]}
    # The topic belongs to the private dataset → anonymous and stranger denied.
    assert c.post("/dataset/all-topic-project-ids", json=body).status_code == 401
    assert (
        c.post("/dataset/all-topic-project-ids", json=body, headers=_h(world, "u2"))
        .status_code
        == 403
    )


# ─────────────────────────────────────────────────────────────────────
# Signed-in-required utility endpoints
# ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("post", "/infer_columns", {"columns": [], "rows": []}),
        ("get", "/upload/sheet/preview?url=x&sheet_name=y", None),
        ("post", "/ollama/pull", {"name": "llama3"}),
        ("get", "/system-settings", None),
        ("get", "/processing-status", None),
    ],
)
def test_utility_endpoints_require_sign_in(world, method, path, payload):
    c = world["client"]
    r = getattr(c, method)(path, json=payload) if payload is not None else getattr(c, method)(path)
    assert r.status_code == 401


def test_system_settings_readable_by_admins_only(world):
    # Deployment-wide configuration (masked provider keys, endpoint URLs):
    # the AI Settings modal reads it in admin mode only; a user's own tier
    # is GET /v1/auth/me/settings.
    assert world["client"].get("/system-settings", headers=_h(world, "u1")).status_code == 403
    r = world["client"].get("/system-settings", headers=_h(world, "admin"))
    assert r.status_code == 200
    body = r.json()
    # Masked keys only — never raw values.
    for k, v in body.items():
        if k.endswith("_api_key") and v:
            assert "sk-" not in v or "…" in v or "*" in v


# ─────────────────────────────────────────────────────────────────────
# WS control token endpoint
# ─────────────────────────────────────────────────────────────────────

def test_ws_token_endpoint_mints_scoped_token(world):
    c = world["client"]
    assert c.post("/v1/auth/ws-token").status_code == 401

    r = c.post("/v1/auth/ws-token", headers=_h(world, "u1"))
    assert r.status_code == 200
    body = r.json()
    from shared.auth.ws_token import verify_ws_control_token

    assert verify_ws_control_token(body["token"]) == str(world["u1"]["id"])
    assert body["expires_in"] > 0


# ─────────────────────────────────────────────────────────────────────
# v2 upload branch: full stack through the real endpoint
# ─────────────────────────────────────────────────────────────────────

def test_upload_sheet_v2_full_stack(world, monkeypatch):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [[1.0, float(len(t.split())), 0.5] for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)

    csv_string = (
        "Title,Description,Link\n"
        "Latent Lab,An engine for exploring embedding spaces in depth,https://x/1\n"
        "Second,Something entirely different about mapping ideas,https://x/2\n"
    )
    body = {
        "name": "v2-upload",
        "slug": "v2-upload",
        "description": "projects",
        "public": False,
        "topics": [],
        "csv_string": csv_string,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        "settings": {"engine": "v2"},
    }
    # Anonymous upload is denied outright.
    assert world["client"].post("/upload/sheet", json=body).status_code == 401

    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text

    from shared.database.database import Dataset
    from shared.database.v2.models import (
        EmbeddingSpace,
        Item,
        Job,
        Source,
    )

    S = world["S"]
    with S() as s:
        ds = s.query(Dataset).filter(Dataset.slug == "v2-upload").one()
        assert ds.settings["engine"] == "v2"
        assert ds.api_key is None          # the plaintext stamp is gone
        assert ds.status == "processing"   # DAG not drained yet
        dataset_id = ds.id

        space = (
            s.query(EmbeddingSpace)
            .filter(EmbeddingSpace.dataset_id == dataset_id)
            .one()
        )
        assert (space.provider, space.model) == ("openai", "fake-embed-model")

        source = s.query(Source).filter(Source.dataset_id == dataset_id).one()
        items = s.query(Item).filter(Item.dataset_id == dataset_id).all()
        assert {i.native_id for i in items} == {"link:https://x/1", "link:https://x/2"}

        queued = s.query(Job).filter(Job.dataset_id == dataset_id).count()
        assert queued > 0

    # Drain the DAG inline (workers would do this in a deployment).
    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)

    with S() as s:
        ds = s.query(Dataset).filter(Dataset.slug == "v2-upload").one()
        assert ds.status == "complete"     # finalize_ingest flipped it
        space = (
            s.query(EmbeddingSpace)
            .filter(EmbeddingSpace.dataset_id == ds.id)
            .one()
        )
        assert space.dims == 3             # frozen by the first batch

    assert calls, "embedder was never invoked"


def test_upload_sheet_legacy_rejects_unknown_settings_key(world):
    """extra='forbid' still holds: a typo'd engine value fails loud."""
    body = {
        "name": "x", "slug": "x", "description": "x", "public": False,
        "topics": [], "csv_string": "a,b\n1,2\n",
        "field_map": {"text": "a"},
        "settings": {"engine": "v3-typo"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 422


# ─────────────────────────────────────────────────────────────────────
# Static regression pin: the plaintext api_key stamp must never return
# ─────────────────────────────────────────────────────────────────────

def test_no_dataset_creation_site_stamps_api_key():
    # Scan EVERY app-server module, not just main.py — the tenant router's
    # provisioning path re-grew the stamp after the P0 scrub because the
    # original pin only read main.py.
    import glob

    for path in glob.glob(
        os.path.join(REPO, "app_server", "**", "*.py"), recursive=True
    ):
        src = open(path).read()
        assert 'api_key=os.environ.get("OPENAI_API_KEY")' not in src, path
        assert "api_key=os.getenv" not in src, path


# ─────────────────────────────────────────────────────────────────────
# Phase 3: compat serving layer — the current client's endpoints render
# a v2 dataset with zero client changes
# ─────────────────────────────────────────────────────────────────────

def _make_v2_dataset(world, monkeypatch, slug):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [[float(len(t)), float(len(t.split())), 0.5] for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)

    csv_string = (
        "Title,Description,Link,Team\n"
        "Latent Lab,An engine for exploring embedding spaces in real depth,https://x/1,4\n"
        "Mapper,Mapping large idea collections into navigable landscapes,https://x/2,7\n"
        "Third,Another project about something entirely different here,https://x/3,4\n"
    )
    body = {
        "name": slug, "slug": slug, "description": "projects", "public": False,
        "topics": [], "csv_string": csv_string,
        "field_map": {"title": "Title", "text": "Description", "link": "Link"},
        # These tests exercise the bottom-up topic producer (topic search,
        # tree, promotion); pin it, since the v2 scheduler now follows the
        # legacy precedence and defaults to top-down.
        "settings": {"engine": "v2", "topic_mode": "bottom_up"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text

    from shared.ingest import drain_queue_sync

    drain_queue_sync(world["S"])
    return calls


def test_v2_serving_data_bounds_and_stream(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-serve")
    c = world["client"]

    bounds = c.get("/dataset/slug/v2-serve/data/bounds", headers=_h(world, "u1"))
    assert bounds.status_code == 200
    b = bounds.json()
    assert b["total"] == 3 and b["stream_key"] == "id"
    assert b["x_max"] >= b["x_min"]

    rows = c.get("/dataset/slug/v2-serve/data", headers=_h(world, "u1")).json()
    assert len(rows) == 3
    from serving_v2 import V2_ID_OFFSET

    for row in rows:
        assert row["id"] >= V2_ID_OFFSET
        assert isinstance(row["x"], float) and isinstance(row["y"], float)
        assert row["title"] in ("Latent Lab", "Mapper", "Third")
        assert row["object_id"] == row["id"]
    # Distinct positions (PCA over distinct descriptions).
    assert len({(r["x"], r["y"]) for r in rows}) == 3

    # Pagination is deterministic and disjoint.
    page1 = c.get(
        "/dataset/slug/v2-serve/data?limit=2&offset=0", headers=_h(world, "u1")
    ).json()
    page2 = c.get(
        "/dataset/slug/v2-serve/data?limit=2&offset=2", headers=_h(world, "u1")
    ).json()
    assert len(page1) == 2 and len(page2) == 1
    assert {r["id"] for r in page1}.isdisjoint({r["id"] for r in page2})

    # Auth still enforced on the v2 branch.
    assert c.get("/dataset/slug/v2-serve/data").status_code == 401
    assert (
        c.get("/dataset/slug/v2-serve/data", headers=_h(world, "u2")).status_code
        == 403
    )


def test_v2_serving_object_detail_and_topics(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-detail")
    c = world["client"]

    rows = c.get("/dataset/slug/v2-detail/data", headers=_h(world, "u1")).json()
    target = next(r for r in rows if r["title"] == "Latent Lab")

    detail = c.get(f"/object/{target['object_id']}", headers=_h(world, "u1"))
    assert detail.status_code == 200
    d = detail.json()
    assert d["title"] == "Latent Lab"
    assert "exploring embedding spaces" in d["text"]
    assert d["link"] == "https://x/1"

    # Object detail respects dataset ACL through the id bridge.
    assert c.get(f"/object/{target['object_id']}").status_code == 401
    assert (
        c.get(f"/object/{target['object_id']}", headers=_h(world, "u2")).status_code
        == 403
    )

    # Topics are empty (Phase 5), not an error.
    topics = c.get("/dataset/slug/v2-detail/topics", headers=_h(world, "u1"))
    assert topics.status_code == 200 and topics.json() == []


def test_v2_serving_metadata_fields(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-meta")
    c = world["client"]

    fields = c.get("/dataset/slug/v2-meta/metadata", headers=_h(world, "u1")).json()
    by_name = {f["name"]: f for f in fields}
    assert "Team" in by_name
    team = by_name["Team"]
    assert team["is_numeric"] is True
    values = {v["value"] for v in team["values"]}
    assert values == {4.0, 7.0}
    # Values key on WIRE ids so client-side joins line up with points.
    from serving_v2 import V2_ID_OFFSET

    assert all(v["object_id"] >= V2_ID_OFFSET for v in team["values"])


def test_v2_search_returns_ranked_neighbors(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-search")
    c = world["client"]

    from shared.database.database import Dataset

    with world["S"]() as s:
        ds_id = s.query(Dataset.id).filter(Dataset.slug == "v2-search").scalar()

    r = c.get(f"/v2/dataset/{ds_id}/search?query=exploring+embedding+spaces&k=2",
              headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert len(results) == 2
    # Scores descend; ids are wire ids; coordinates come from the layout.
    assert results[0]["score"] >= results[1]["score"]
    from serving_v2 import V2_ID_OFFSET

    for hit in results:
        assert hit["id"] >= V2_ID_OFFSET
        assert hit["x"] is not None and hit["y"] is not None

    # ACL: anonymous and strangers blocked; legacy datasets rejected.
    assert c.get(f"/v2/dataset/{ds_id}/search?query=x").status_code == 401
    assert (
        c.get(f"/v2/dataset/{ds_id}/search?query=x", headers=_h(world, "u2"))
        .status_code
        == 403
    )
    assert (
        c.get(f"/v2/dataset/{world['priv_id']}/search?query=x",
              headers=_h(world, "u1")).status_code
        == 400
    )


def test_v2_live_url_creation_enqueues_initial_sync(world, monkeypatch):
    """POST /create-live-url-dataset with engine=v2: dataset row in
    'processing', frozen space, v2 source, one queued source_sync job —
    and the legacy pending poller never sees it."""
    c = world["client"]
    body = {
        "name": "v2-live", "description": "d", "public": False,
        "source_type": "git",
        "source_url": "https://github.com/example/repo.git",
        "source_ref": "main",
        "sync_interval_seconds": 300,
        "settings": {"engine": "v2"},
    }
    r = c.post("/create-live-url-dataset", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    ds_id = r.json()["dataset_id"]

    from shared.database.database import Dataset
    from shared.database.v2.models import EmbeddingSpace, Job, Source

    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        assert ds.status == "processing"
        assert (ds.settings or {}).get("engine") == "v2"
        assert (
            s.query(Source).filter(Source.dataset_id == ds_id).count() == 1
        )
        assert (
            s.query(EmbeddingSpace)
            .filter(EmbeddingSpace.dataset_id == ds_id)
            .count()
            == 1
        )
        sync_jobs = (
            s.query(Job)
            .filter(Job.dataset_id == ds_id, Job.kind == "source_sync")
            .all()
        )
        assert len(sync_jobs) == 1 and sync_jobs[0].state == "queued"


# ─────────────────────────────────────────────────────────────────────
# Post-review hardening: reprocess/recovery, creation-failure status,
# addl overlays, append guard (endpoint level)
# ─────────────────────────────────────────────────────────────────────

def test_v2_reprocess_csv_refits_and_recovers_from_error(world, monkeypatch):
    """v2 CSV reprocess = refit a NEW promoted generation via the queue —
    never the legacy 'pending' flip (the poller skips v2 datasets, so that
    flip would strand them). Also the documented recovery path for
    status='error'."""
    _make_v2_dataset(world, monkeypatch, "v2-reproc")
    c = world["client"]

    from shared.database.database import Dataset
    from shared.database.v2.models import Job, Projection

    with world["S"]() as s:
        ds_id = s.query(Dataset.id).filter(Dataset.slug == "v2-reproc").scalar()

    # Owner-only, and 409 while processing (unchanged contract).
    assert c.post(f"/dataset/{ds_id}/reprocess").status_code == 401
    assert (
        c.post(f"/dataset/{ds_id}/reprocess", headers=_h(world, "u2")).status_code
        == 403
    )

    r = c.post(f"/dataset/{ds_id}/reprocess", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text

    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        assert ds.status == "updating"     # NOT 'pending' — poller-proof
        # The analysis plane is rebuilt from scratch: a refit of the layout
        # as a new PROMOTED generation (``schedule_analysis_rebuild``), with
        # one topic build per selected producer gated on it.
        fit = (
            s.query(Job)
            .filter(
                Job.dataset_id == ds_id,
                Job.kind == "project_refit",
                Job.state == "queued",
            )
            .one()
        )
        assert fit.payload["generation"] == 2
        assert fit.payload["auto_promote"] is True
        assert fit.payload["method"] in ("pca", "umap")
        topic_builds = (
            s.query(Job)
            .filter(Job.dataset_id == ds_id, Job.kind.in_(["topics_top_down", "topics_rebuild"]), Job.state == "queued")
            .all()
        )
        assert topic_builds and all(fit.id in (j.depends_on or []) for j in topic_builds)

    from shared.ingest import drain_queue_sync

    drain_queue_sync(world["S"])

    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        assert ds.status == "complete"
        projections = (
            s.query(Projection)
            .filter(Projection.dataset_id == ds_id)
            .order_by(Projection.generation)
            .all()
        )
        # Gen 1 stepped back to 'ready'; the refit generation is promoted.
        assert [p.state for p in projections] == ["ready", "promoted"]

    # Recovery from 'error' (the state terminal job failures now produce).
    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        ds.status = "error"
        s.commit()
    r = c.post(f"/dataset/{ds_id}/reprocess", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    drain_queue_sync(world["S"])
    with world["S"]() as s:
        assert s.get(Dataset, ds_id).status == "complete"


def test_v2_reprocess_live_enqueues_manual_sync(world, monkeypatch):
    """Live v2 reprocess routes through source_sync with the manual flag
    (the ADR-059 pause override), not the legacy pending flip."""
    c = world["client"]
    body = {
        "name": "v2-live-reproc", "description": "d", "public": False,
        "source_type": "git",
        "source_url": "https://github.com/example/repo2.git",
        "source_ref": "main",
        "sync_interval_seconds": 300,
        "settings": {"engine": "v2"},
    }
    r = c.post("/create-live-url-dataset", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    ds_id = r.json()["dataset_id"]

    from shared.database.database import Dataset
    from shared.database.v2.models import Job

    # Simulate the initial sync having finished (and pause the dataset —
    # reprocess is the documented pause override).
    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        ds.status = "complete"
        ds.sync_paused = True
        s.commit()
        # Clear the creation-time sync job so the reprocess enqueue is
        # observable on its own.
        initial = (
            s.query(Job)
            .filter(Job.dataset_id == ds_id, Job.kind == "source_sync")
            .one()
        )
        initial.state = "done"
        s.commit()

    r = c.post(f"/dataset/{ds_id}/reprocess", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text

    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        assert ds.status == "processing"
        job = (
            s.query(Job)
            .filter(
                Job.dataset_id == ds_id,
                Job.kind == "source_sync",
                Job.state == "queued",
            )
            .one()
        )
        assert job.payload.get("manual") is True


def test_v2_upload_failure_marks_dataset_error_not_ghost(world, monkeypatch):
    """A failure AFTER the dataset row commits must leave status='error',
    not a ghost stuck on 'processing' that nothing will ever advance."""
    import shared.ingest as shared_ingest

    def _boom(*a, **k):
        raise RuntimeError("simulated space-freeze failure")

    monkeypatch.setattr(shared_ingest, "ensure_primary_space", _boom)

    body = {
        "name": "v2-ghost", "slug": "v2-ghost", "description": "d",
        "public": False, "topics": [],
        "csv_string": "Title,Description\nA,Something long enough to embed here\n",
        "field_map": {"title": "Title", "text": "Description"},
        "settings": {"engine": "v2"},
    }
    r = world["client"].post("/upload/sheet", json=body, headers=_h(world, "u1"))
    assert r.status_code >= 500

    from shared.database.database import Dataset

    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.slug == "v2-ghost").one()
        assert ds.status == "error"


def test_v2_addl_overlays_skip_loudly_never_500(world, monkeypatch):
    """Mixed legacy/v2 addl combinations must never 500 or silently plot
    wrong coordinates: v2 primaries serve their own rows (overlay skipped),
    legacy primaries skip v2 addl datasets."""
    _make_v2_dataset(world, monkeypatch, "v2-addl")
    c = world["client"]

    from shared.database.database import Dataset

    with world["S"]() as s:
        v2_id = s.query(Dataset.id).filter(Dataset.slug == "v2-addl").scalar()

    # v2 primary + legacy addl: 200, primary rows served.
    r = c.get(
        f"/dataset/slug/v2-addl/data?addl={world['priv_id']}",
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200 and len(r.json()) == 3

    # Same through the id-based endpoint.
    r = c.get(f"/dataset/{v2_id}/data?addl={world['priv_id']}",
              headers=_h(world, "u1"))
    assert r.status_code == 200 and len(r.json()) == 3

    # Legacy primary + v2 addl: 200 (v2 overlay skipped, not crashed).
    r = c.get(f"/dataset/{world['priv_id']}/data?addl={v2_id}",
              headers=_h(world, "u1"))
    assert r.status_code == 200

    # v2 dataset has no legacy reducers: reducer_id 404s cleanly.
    r = c.get(f"/dataset/{v2_id}/data?reducer_id=999", headers=_h(world, "u1"))
    assert r.status_code == 404


def test_v2_append_goes_through_the_diff_engine(world, monkeypatch):
    """ADR-078 phase D: /append on a CSV-backed v2 dataset is a delta batch
    through the diff engine (it used to answer 400). Canonical keys map back
    onto the source's field map; the dataset flips to 'updating' until the
    follow-ups finalize it; the new row renders."""
    _make_v2_dataset(world, monkeypatch, "v2-append")
    c = world["client"]

    from shared.database.database import Dataset

    with world["S"]() as s:
        v2_id = s.query(Dataset.id).filter(Dataset.slug == "v2-append").scalar()

    r = c.post(
        f"/dataset/{v2_id}/append",
        json={"items": [{"title": "Fourth", "text": "A fourth project about yet another thing", "link": "https://x/4"}]},
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "success": True, "appended": 1, "modified": 0, "unchanged": 0,
        "dataset_id": v2_id, "engine": "v2",
    }
    with world["S"]() as s:
        assert s.get(Dataset, v2_id).status == "updating"
    from shared.ingest import drain_queue_sync

    drain_queue_sync(world["S"])
    with world["S"]() as s:
        assert s.get(Dataset, v2_id).status == "complete"
    rows = c.get("/dataset/slug/v2-append/data", headers=_h(world, "u1")).json()
    assert {row["title"] for row in rows} == {"Latent Lab", "Mapper", "Third", "Fourth"}
    # Non-owners cannot append; a missing dataset is 404.
    assert c.post(f"/dataset/{v2_id}/append", json={"items": [{"title": "x", "text": "y"}]}, headers=_h(world, "u2")).status_code == 403


# ─────────────────────────────────────────────────────────────────────
# Phase 4: raw-batch retention + true re-ingest, legacy→v2 migration,
# delete-path parity, folder-door creation gate
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def fake_storage(monkeypatch):
    """In-memory object storage for the retention path."""
    blobs = {}

    from shared.storage import operations as ops

    def _upload_file(content, name, content_type, metadata=None, folder_path=None):
        blobs[name] = content.encode() if isinstance(content, str) else content
        return True

    monkeypatch.setattr(ops, "upload_file", _upload_file)
    monkeypatch.setattr(ops, "get_file", lambda name: blobs.get(name))
    return blobs


def test_v2_reprocess_reingests_and_heals_from_retained_batches(
    world, monkeypatch, fake_storage
):
    """Retention makes /reprocess a TRUE re-ingest: derived rows lost outside
    the engine (here: an item's embeddings wiped) are recomputed from the
    retained deliveries and the item returns to the map."""
    _make_v2_dataset(world, monkeypatch, "v2-retained")
    c = world["client"]

    from shared.database.database import Dataset
    from shared.database.v2.models import (
        ChunkSet,
        Item,
        ItemEmbedding,
        Job,
        Projection,
        ProjectionPoint,
        Source as V2Source,
    )

    S = world["S"]
    with S() as s:
        ds_id = s.query(Dataset.id).filter(Dataset.slug == "v2-retained").scalar()
        source = s.query(V2Source).filter(V2Source.dataset_id == ds_id).one()
        keys = (source.config or {}).get("raw_batches")
        assert keys and keys[0] in fake_storage  # retention happened

        # Simulate out-of-band derived-row loss for one item.
        victim = (
            s.query(Item)
            .filter(Item.dataset_id == ds_id, Item.lifecycle == "active")
            .order_by(Item.id)
            .first()
        )
        victim_id = victim.id
        s.query(ItemEmbedding).filter(ItemEmbedding.item_id == victim_id).delete()
        for cs_row in s.query(ChunkSet).filter(ChunkSet.item_id == victim_id):
            s.delete(cs_row)  # chunks + chunk embeddings cascade
        s.commit()

    r = c.post(f"/dataset/{ds_id}/reprocess", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    assert "re-ingest" in r.json()["message"]

    with S() as s:
        assert s.get(Dataset, ds_id).status == "updating"
        assert (
            s.query(Job)
            .filter(Job.dataset_id == ds_id, Job.kind == "reingest",
                    Job.state == "queued")
            .count()
            == 1
        )

    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)

    with S() as s:
        assert s.get(Dataset, ds_id).status == "complete"
        # The healed item has its embedding back and sits on the map again.
        assert (
            s.query(ItemEmbedding)
            .filter(ItemEmbedding.item_id == victim_id)
            .count()
            == 1
        )
        proj = (
            s.query(Projection)
            .filter(Projection.dataset_id == ds_id,
                    Projection.state == "promoted")
            .order_by(Projection.id.desc())
            .first()
        )
        placed = {
            p.unit_id
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }
        assert victim_id in placed


def test_legacy_dataset_migrates_to_v2_verbatim(world, monkeypatch):
    """Spec §9: objects → items on the whole-chunk lane, embeddings copied
    VERBATIM (provider never called), dims mismatches quarantined, metadata
    table merged, analysis regenerated, atomic engine cutover — legacy rows
    left untouched."""
    import sqlalchemy as sa

    from shared.database.database import Dataset, Object
    from shared.database.v2.models import Item, ItemEmbedding, Projection
    from shared.ingest import steps as ingest_steps

    monkeypatch.setattr(
        ingest_steps, "_embed_texts",
        lambda *a, **k: pytest.fail("provider called during migration"),
    )

    S = world["S"]
    with S() as s:
        u1 = world["u1"]
        legacy = Dataset(
            name="legacy-ds", slug="legacy-ds", description="d",
            owner_id=str(u1["id"]), owner_email=u1["email"], public=False,
            data_type="csv", status="complete", settings={},
        )
        s.add(legacy)
        s.flush()
        ds_id = legacy.id
        objs = [
            Object(dataset_id=ds_id, identifier=f"row-{i}", title=f"t{i}",
                   text=f"legacy object number {i} with some text",
                   link=f"https://x/{i}", group="g1",
                   embedding=[float(i), 1.0, 2.0])
            for i in range(3)
        ]
        # One mismatched-dims row: must quarantine, never re-embed.
        objs.append(
            Object(dataset_id=ds_id, identifier="bad-dims", title="bad",
                   text="mismatched vector", embedding=[1.0, 2.0])
        )
        s.add_all(objs)
        s.commit()
        legacy_object_ids = [o.id for o in objs]

        # Dynamic metadata table with one extra column.
        s.execute(sa.text(
            f'CREATE TABLE IF NOT EXISTS "metadata-table-{ds_id}" '
            "(object_id integer, dataset_id integer, stars integer)"
        ))
        s.execute(sa.text(
            f'INSERT INTO "metadata-table-{ds_id}" VALUES '
            f"({legacy_object_ids[0]}, {ds_id}, 5)"
        ))
        s.commit()

    import shared.migration_v2 as migration
    from shared.ingest import drain_queue_sync
    from shared.jobs import get_handler

    with S() as s:
        job = migration.enqueue_migration(s, ds_id)
        assert job.kind == "migrate_dataset"
    drain_queue_sync(S)

    with S() as s:
        ds = s.get(Dataset, ds_id)
        assert (ds.settings or {}).get("engine") == "v2"       # cutover
        assert ds.status == "complete"
        items = {
            i.native_id: i
            for i in s.query(Item).filter(
                Item.dataset_id == ds_id, Item.lifecycle == "active"
            )
        }
        assert set(items) == {"row-0", "row-1", "row-2"}       # bad-dims quarantined
        for i in range(3):
            ie = (
                s.query(ItemEmbedding)
                .filter(ItemEmbedding.item_id == items[f"row-{i}"].id)
                .one()
            )
            assert ie.vector == pytest.approx([float(i), 1.0, 2.0])  # verbatim
        # Metadata-table column merged into item.metadata.
        assert items["row-0"].item_metadata["stars"] == 5
        assert items["row-0"].item_metadata["group"] == "g1"
        # Analysis regenerated: a promoted projection exists.
        assert (
            s.query(Projection)
            .filter(Projection.dataset_id == ds_id,
                    Projection.state == "promoted")
            .count()
            == 1
        )
        # Legacy rows untouched (rollback = unset the flag).
        assert s.query(Object).filter(Object.dataset_id == ds_id).count() == 4

    # And the compat layer now serves it.
    rows = world["client"].get(
        "/dataset/slug/legacy-ds/data", headers=_h(world, "u1")
    ).json()
    assert len(rows) == 3


def test_author_chunked_dataset_refuses_migration(world):
    from shared.database.database import Dataset

    import shared.migration_v2 as migration

    S = world["S"]
    with S() as s:
        u1 = world["u1"]
        ds = Dataset(
            name="author-ds", slug="author-ds", description="d",
            owner_id=str(u1["id"]), owner_email=u1["email"], public=False,
            data_type="live_folder", status="complete",
            settings={"code_chunking_method": "author"},
        )
        s.add(ds)
        s.commit()
        with pytest.raises(RuntimeError, match="author"):
            migration.migrate_dataset(s, {"dataset_id": ds.id})


def test_delete_dataset_purges_v2_rows(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-doomed")
    c = world["client"]

    from shared.database.database import Dataset
    from shared.database.v2.models import (
        Chunk,
        ChunkEmbedding,
        ChunkSet,
        DatasetEvent,
        EmbeddingSpace,
        Item,
        ItemEmbedding,
        Job,
        Projection,
        Source as V2Source,
    )

    S = world["S"]
    with S() as s:
        ds_id = s.query(Dataset.id).filter(Dataset.slug == "v2-doomed").scalar()
        item_ids = [
            i for (i,) in s.query(Item.id).filter(Item.dataset_id == ds_id)
        ]
        assert item_ids  # something to purge

    r = c.delete(f"/dataset/{ds_id}", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text

    with S() as s:
        assert s.get(Dataset, ds_id) is None
        for model, col in (
            (Item, Item.dataset_id),
            (V2Source, V2Source.dataset_id),
            (EmbeddingSpace, EmbeddingSpace.dataset_id),
            (Job, Job.dataset_id),
            (DatasetEvent, DatasetEvent.dataset_id),
            (Projection, Projection.dataset_id),
        ):
            assert s.query(model).filter(col == ds_id).count() == 0, model
        assert (
            s.query(ItemEmbedding)
            .filter(ItemEmbedding.item_id.in_(item_ids))
            .count()
            == 0
        )
        assert (
            s.query(ChunkEmbedding)
            .join(Chunk, Chunk.id == ChunkEmbedding.chunk_id)
            .join(ChunkSet, ChunkSet.id == Chunk.chunk_set_id)
            .filter(ChunkSet.item_id.in_(item_ids))
            .count()
            == 0
        )


def test_folder_door_creation_enforces_allowlist(world, monkeypatch, tmp_path):
    c = world["client"]
    allowed = tmp_path / "data-root"
    allowed.mkdir()
    (allowed / "project").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(allowed))

    body = {
        "name": "folder-live", "description": "d", "public": False,
        "source_type": "folder",
        "source_url": str(outside),
        "sync_interval_seconds": 60,
        "settings": {"engine": "v2"},
    }
    r = c.post("/create-live-url-dataset", json=body, headers=_h(world, "u1"))
    assert r.status_code == 403  # outside the allowlist

    body["source_url"] = str(allowed / "project")
    r = c.post("/create-live-url-dataset", json=body, headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    ds_id = r.json()["dataset_id"]

    from shared.database.database import Dataset
    from shared.database.v2.models import Job

    with world["S"]() as s:
        ds = s.get(Dataset, ds_id)
        assert ds.folder_path == str(allowed / "project")  # the source itself
        assert (
            s.query(Job)
            .filter(Job.dataset_id == ds_id, Job.kind == "source_sync",
                    Job.state == "queued")
            .count()
            == 1
        )


# ─────────────────────────────────────────────────────────────────────
# Phase 5: unified topics on the wire, depth tree, generation promotion
# ─────────────────────────────────────────────────────────────────────

def test_v2_topics_serving_tree_and_promotion(world, monkeypatch):
    import shared.analysis.topics_bottom_up as bu

    monkeypatch.setattr(
        bu, "_llm_extract_topics",
        lambda title, content: {
            "Latent Lab": ["embedding spaces", "covid-19"],
            "Mapper": ["embedding spaces"],
            "Third": ["something else"],
        }.get(title, []),
    )
    monkeypatch.setattr(
        bu, "_llm_canonicalize_group",
        lambda members: {
            "canonical_name": members[0]["text"],
            "merge": [members[0]["text"]],
            "reject": [m["text"] for m in members[1:]],
        },
    )

    _make_v2_dataset(world, monkeypatch, "v2-topics")
    c = world["client"]

    from shared.database.database import Dataset

    with world["S"]() as s:
        ds_id = s.query(Dataset.id).filter(Dataset.slug == "v2-topics").scalar()

    # The legacy topics wire shape, produced by the unified system.
    rows = c.get("/dataset/slug/v2-topics/topics", headers=_h(world, "u1")).json()
    assert rows, "topics should be on the wire"
    by_text = {r["text"]: r for r in rows}
    assert "embedding spaces" in by_text
    assert "covid-19" in by_text                      # punctuation preserved
    top = by_text["embedding spaces"]
    assert top["extraction_method"] == "bottom_up"
    assert top["member_count"] == 2                   # counts reach the client
    assert top["ranking"] == 1                        # raw-count rank
    from serving_v2 import V2_ID_OFFSET

    assert all(r["id"] >= V2_ID_OFFSET for r in rows)
    assert all(isinstance(r["x"], float) for r in rows)

    # The persisted depth tree (complete; flat here — few topics).
    tree = c.get(
        f"/v2/dataset/{ds_id}/topics/tree", headers=_h(world, "u1")
    ).json()
    assert tree["producer"] == "bottom_up" and len(tree["nodes"]) >= 3
    assert all(n["level"] == 0 for n in tree["nodes"])

    # Generations + explicit promotion (owner-only).
    gens = c.get(
        f"/v2/dataset/{ds_id}/projections", headers=_h(world, "u1")
    ).json()
    assert len(gens) == 1 and gens[0]["state"] == "promoted"

    from shared.analysis.generations import project_refit
    from shared.database.v2.models import EmbeddingSpace

    with world["S"]() as s:
        space_id = (
            s.query(EmbeddingSpace.id)
            .filter(EmbeddingSpace.dataset_id == ds_id)
            .scalar()
        )
        refit = project_refit(
            s, {"dataset_id": ds_id, "space_id": space_id, "generation": 2}
        )
    gen2_id = refit["projection_id"]

    r = c.post(f"/v2/dataset/{ds_id}/projection/{gen2_id}/promote")
    assert r.status_code == 401
    r = c.post(
        f"/v2/dataset/{ds_id}/projection/{gen2_id}/promote",
        headers=_h(world, "u2"),
    )
    assert r.status_code == 403
    r = c.post(
        f"/v2/dataset/{ds_id}/projection/{gen2_id}/promote",
        headers=_h(world, "u1"),
    )
    assert r.status_code == 200, r.text

    gens = {
        g["id"]: g["state"]
        for g in c.get(
            f"/v2/dataset/{ds_id}/projections", headers=_h(world, "u1")
        ).json()
    }
    assert gens[gen2_id] == "promoted"
    assert list(gens.values()).count("promoted") == 1


# ─────────────────────────────────────────────────────────────────────
# Cross-dataset track X0 (D29–D33): federated topic search
# ─────────────────────────────────────────────────────────────────────

def test_x0_federated_topic_search(world, monkeypatch):
    import shared.analysis.topics_bottom_up as bu

    monkeypatch.setattr(
        bu, "_llm_extract_topics",
        lambda title, content: {
            "Latent Lab": ["carbon capture"],
            "Mapper": ["carbon capture", "urban design"],
            "Third": ["something else"],
        }.get(title, []),
    )
    monkeypatch.setattr(
        bu, "_llm_canonicalize_group",
        lambda members: {
            "canonical_name": members[0]["text"],
            "merge": [members[0]["text"]],
            "reject": [m["text"] for m in members[1:]],
        },
    )
    _make_v2_dataset(world, monkeypatch, "x0-owned")
    c = world["client"]

    # Anonymous: the lens requires sign-in (it is "my datasets").
    assert c.get("/v2/topics/search?q=carbon").status_code == 401

    # Owner finds the topic across their datasets, with counts.
    r = c.get("/v2/topics/search?q=carbon", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    body = r.json()
    by_slug = {d["slug"]: d for d in body["datasets"]}
    assert "x0-owned" in by_slug
    hit = by_slug["x0-owned"]["topics"][0]
    assert hit["text"] == "carbon capture"
    assert hit["member_count"] == 2
    assert hit["producer"] == "bottom_up"
    assert by_slug["x0-owned"]["engine"] == "v2"

    # The stranger's default search sees NOTHING of u1's private dataset —
    # and include_public=true only adds PUBLIC datasets (D31), which
    # x0-owned is not.
    for url in ("/v2/topics/search?q=carbon",
                "/v2/topics/search?q=carbon&include_public=true"):
        r = c.get(url, headers=_h(world, "u2"))
        assert r.status_code == 200
        assert all(d["slug"] != "x0-owned" for d in r.json()["datasets"])

    # Legacy federation floor: u1's legacy private dataset has a topic
    # row ("secret topic", seeded by the world fixture) — found by owner,
    # invisible to the stranger even with include_public.
    r = c.get("/v2/topics/search?q=secret", headers=_h(world, "u1"))
    slugs = {d["slug"]: d for d in r.json()["datasets"]}
    assert "priv" in slugs and slugs["priv"]["engine"] == "legacy"
    assert slugs["priv"]["topics"][0]["text"] == "secret topic"
    r = c.get("/v2/topics/search?q=secret&include_public=true",
              headers=_h(world, "u2"))
    assert all(d["slug"] != "priv" for d in r.json()["datasets"])

    # Public reach (D31): make the dataset public — now the stranger
    # finds it, but only WITH the explicit toggle.
    from shared.database.database import Dataset

    with world["S"]() as s:
        ds = s.query(Dataset).filter(Dataset.slug == "x0-owned").one()
        ds.public = True
        s.commit()
    r = c.get("/v2/topics/search?q=carbon", headers=_h(world, "u2"))
    assert all(d["slug"] != "x0-owned" for d in r.json()["datasets"])
    r = c.get("/v2/topics/search?q=carbon&include_public=true",
              headers=_h(world, "u2"))
    assert any(d["slug"] == "x0-owned" for d in r.json()["datasets"])

    # Alias matching: merged raw strings are searchable identities.
    with world["S"]() as s:
        from shared.database.v2.models import TopicNode, TopicSet

        ds_id = s.query(Dataset.id).filter(Dataset.slug == "x0-owned").scalar()
        ts_id = (
            s.query(TopicSet.id)
            .filter(TopicSet.dataset_id == ds_id, TopicSet.state == "ready")
            .scalar()
        )
        node = (
            s.query(TopicNode)
            .filter(TopicNode.topic_set_id == ts_id,
                    TopicNode.canonical_text == "carbon capture")
            .one()
        )
        node.aliases = ["co2 removal"]
        s.commit()
    r = c.get("/v2/topics/search?q=co2+removal", headers=_h(world, "u1"))
    hits = [t for d in r.json()["datasets"] for t in d["topics"]]
    assert any(t["text"] == "carbon capture" for t in hits)

    # Wildcard characters in q are literals, not patterns.
    r = c.get("/v2/topics/search?q=%25%25", headers=_h(world, "u1"))
    assert r.status_code == 200 and r.json()["total_topics"] == 0


# ─────────────────────────────────────────────────────────────────────
# The embedding pair is ONE decision: every settings write and every
# door runs through shared.ai_client.settings.resolve_embedding_space,
# so a user's Cohere pin can never meet the deployment's OpenAI model
# in an embed job (the Generate failure this replaced).
# ─────────────────────────────────────────────────────────────────────

def _set_user_settings(world, who, settings):
    from shared.ai_client.settings import invalidate_user_settings
    from shared.database.models.auth import User

    with world["S"]() as s:
        u = s.get(User, world[who]["id"])
        u.settings = settings
        s.commit()
    invalidate_user_settings(world[who]["id"])


def test_user_settings_patch_refuses_a_half_pinned_embedding_pair(world, monkeypatch):
    c = world["client"]
    # The deployment embeds with openai/text-embedding-3-small.
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    try:
        # The AI Settings modal's provider click: provider set, model
        # blanked. Storing it used to pin cohere + the deployment's OpenAI
        # model on every v2 dataset the user created.
        r = c.patch(
            "/v1/auth/me/settings",
            json={"embedding_provider": "cohere", "embedding_model": ""},
            headers=_h(world, "u1"),
        )
        assert r.status_code == 422, r.text
        assert "pinned in your AI Settings" in r.json()["detail"]
        assert "no cohere embedding model is configured" in r.json()["detail"]

        # A whole, coherent pair is accepted...
        r = c.patch(
            "/v1/auth/me/settings",
            json={"embedding_provider": "cohere", "embedding_model": "embed-v4.0"},
            headers=_h(world, "u1"),
        )
        assert r.status_code == 200, r.text
        eff = r.json()["effective_settings"]
        assert (eff["embedding_provider"], eff["embedding_model"]) == ("cohere", "embed-v4.0")

        # ...and "Use deployment default" (both keys null) un-pins it whole:
        # the effective pair is the deployment's again, and both keys
        # report as inherited.
        r = c.patch(
            "/v1/auth/me/settings",
            json={"embedding_provider": None, "embedding_model": None},
            headers=_h(world, "u1"),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        eff = body["effective_settings"]
        assert (eff["embedding_provider"], eff["embedding_model"]) == (
            "openai", "text-embedding-3-small",
        )
        assert {"embedding_provider", "embedding_model"} <= set(body["inherited_from_system"])
    finally:
        _set_user_settings(world, "u1", {})


def test_tenant_settings_patch_validates_the_pair_and_blank_deletes(world, monkeypatch):
    import hashlib
    import hmac as _hmac
    import json as _json

    from shared.database.models.auth import Tenant

    c = world["client"]
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    secret = "ab" * 32
    with world["S"]() as s:
        s.add(Tenant(slug="acme", name="Acme", hmac_secret=secret, default_user_settings={}))
        s.commit()

    def _patch(payload, key=secret):
        raw = _json.dumps(payload).encode("utf-8")
        sig = "sha256=" + _hmac.new(key.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        return c.patch(
            "/tenants/acme/settings",
            content=raw,
            headers={"Content-Type": "application/json", "X-Tenant-Signature-256": sig},
        )

    def _stored():
        with world["S"]() as s:
            return dict(s.query(Tenant).filter(Tenant.slug == "acme").one().default_user_settings or {})

    # HMAC still gates the template (a bad key never reaches validation).
    assert _patch({"embedding_provider": "cohere"}, key="cd" * 32).status_code == 401

    # An incompatible pair in the tenant template is refused: every v2
    # dataset the tenant's users create would fail in the embed step.
    r = _patch({"embedding_provider": "cohere", "embedding_model": "text-embedding-3-small"})
    assert r.status_code == 422, r.text
    assert "tenant acme's default settings" in r.json()["detail"]
    assert _stored() == {}

    r = _patch({"embedding_provider": "cohere", "embedding_model": "embed-v4.0"})
    assert r.status_code == 200, r.text
    assert _stored() == {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}

    # null deletes, and so does a blanked string — never stored as a
    # "no model" pin on top of the deployment default.
    r = _patch({"embedding_provider": None, "embedding_model": ""})
    assert r.status_code == 200, r.text
    assert _stored() == {}


def test_sheet_door_decides_the_pair_before_the_row_exists(world, monkeypatch):
    from shared.database.database import Dataset

    c = world["client"]
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    # The legacy door writes the converted CSV to object storage before
    # the row exists; the test world has no bucket.
    uploaded = []
    monkeypatch.setattr(
        sys.modules["main"], "upload_csv", lambda csv, key: uploaded.append(key) or True
    )

    def _upload(slug, settings=None):
        body = {
            "name": slug, "slug": slug, "description": "x", "public": False,
            "topics": [], "csv_string": "a,b\nhello world,2\n",
            "field_map": {"text": "a"},
        }
        if settings is not None:
            body["settings"] = settings
        return c.post("/upload/sheet", json=body, headers=_h(world, "u1"))

    def _settings_of(slug):
        with world["S"]() as s:
            return dict(s.query(Dataset).filter(Dataset.slug == slug).one().settings or {})

    try:
        # The user tier pins a coherent Cohere pair. The LEGACY door embeds
        # with the deployment pair regardless, and now records THAT pair on
        # the dataset instead of a pair its vectors will not come from.
        # (The built-in default is v2 since ADR-078 phase P, so the legacy
        # door is asked for explicitly.)
        _set_user_settings(
            world, "u1", {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
        )
        assert _upload("legacy-pair", settings={"engine": "legacy"}).status_code == 200
        st = _settings_of("legacy-pair")
        assert (st["embedding_provider"], st["embedding_model"]) == (
            "openai", "text-embedding-3-small",
        )

        # The v2 door honours the user tier — and refuses a half pin BEFORE
        # any row exists, naming the fix, instead of freezing cohere +
        # text-embedding-3-small and failing 200 embed jobs later.
        _set_user_settings(
            world, "u1", {"embedding_provider": "cohere", "embedding_model": ""}
        )
        r = _upload("v2-half-pin", settings={"engine": "v2"})
        assert r.status_code == 422, r.text
        assert "Cannot create the dataset" in r.json()["detail"]
        assert "pinned in your AI Settings" in r.json()["detail"]
        with world["S"]() as s:
            assert s.query(Dataset).filter(Dataset.slug == "v2-half-pin").first() is None

        # A broken DEPLOYMENT pair fails every door the same way, up front —
        # before the CSV is converted and uploaded, not after.
        _set_user_settings(world, "u1", {})
        monkeypatch.setenv("EMBEDDING_PROVIDER", "cohere")
        uploaded.clear()
        r = _upload("legacy-broken-deployment")
        assert r.status_code == 422, r.text
        assert "cannot run on the 'cohere' provider" in r.json()["detail"]
        assert uploaded == []
    finally:
        _set_user_settings(world, "u1", {})


def test_generate_approve_decides_the_pair_before_creating_anything(world, monkeypatch):
    """The exact production path: Generate → Approve with AI Settings
    pinning Cohere and the model blanked. Nothing may be created; once the
    settings are fixed the build starts with the recorded pair frozen."""
    from shared.database.database import Dataset
    from shared.database.v2.models import EmbeddingSpace, GenerationConversation
    from shared.generate import create_conversation

    c = world["client"]
    monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("COHERE_API_KEY", "co-test")
    monkeypatch.setenv("LATENTLAB_GENERATE_WORKERS", "1")
    plan = {
        "title": "pair corpus",
        "sources": [
            {"collector": "open_data", "params": {"source": "hackernews", "query": "x"}}
        ],
    }
    with world["S"]() as s:
        conv = create_conversation(s, str(world["u1"]["id"]), title="pair")
        conv.plan = plan
        conv.status = "plan_proposed"
        s.commit()
        conv_id = conv.id

    def _conv():
        with world["S"]() as s:
            row = s.get(GenerationConversation, conv_id)
            return row.status, row.dataset_id

    try:
        _set_user_settings(
            world, "u1", {"embedding_provider": "cohere", "embedding_model": ""}
        )
        r = c.post(f"/generate/conversations/{conv_id}/approve", headers=_h(world, "u1"))
        assert r.status_code == 422, r.text
        assert "Cannot build" in r.json()["detail"]
        assert "pinned in your AI Settings" in r.json()["detail"]
        # No dataset, no space, and the plan is still approvable.
        assert _conv() == ("plan_proposed", None)
        with world["S"]() as s:
            assert s.query(Dataset).filter(Dataset.name == "pair corpus").first() is None

        # Fixed in AI Settings: the build starts, the dataset records the
        # pair, and the space is frozen to exactly that pair.
        _set_user_settings(
            world, "u1", {"embedding_provider": "cohere", "embedding_model": "embed-v4.0"}
        )
        r = c.post(f"/generate/conversations/{conv_id}/approve", headers=_h(world, "u1"))
        assert r.status_code < 300, r.text
        status, ds_id = _conv()
        assert status == "approved" and ds_id
        with world["S"]() as s:
            ds = s.get(Dataset, ds_id)
            assert ds.settings["engine"] == "v2"
            assert (ds.settings["embedding_provider"], ds.settings["embedding_model"]) == (
                "cohere", "embed-v4.0",
            )
            space = (
                s.query(EmbeddingSpace)
                .filter(EmbeddingSpace.dataset_id == ds_id, EmbeddingSpace.is_primary.is_(True))
                .one()
            )
            assert (space.provider, space.model, space.dims) == ("cohere", "embed-v4.0", 0)
    finally:
        _set_user_settings(world, "u1", {})

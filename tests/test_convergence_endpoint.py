"""GET /dataset/{id}/convergence endpoint tests (spec §6.3) against the REAL
app_server/main.py, backed by in-memory SQLite (the legacy models are
SQLite-compatible — same trick as test_bounds_overview.py) with the heavy
native imports stubbed exactly like test_app_server_auth.py.

Covers: the owner/public/anon auth matrix on BOTH datasets, 422 on
embedding-model mismatch (with the density-mode hint), 422 on addl == id,
the v2 guard rails (no frozen space 422, no layout 404), 404s, the object-storage cache hit
short-circuit, force=true recompute, LLM region labels, and the
displayed_dataset_ids auth gate on the QA endpoints.

Auth identity is driven through a get_current_user dependency override — the
JWT plumbing itself is covered by test_app_server_auth.py; here we exercise
the endpoint's own owner/public checks.

Needs numpy/scipy/fastapi/sqlalchemy (+ the shared package's import chain);
skipped in minimal environments.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import types

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("pgvector")  # shared.database.v2 (imported via serving_v2)

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)


# --- Heavy-native-lib stubs (verbatim pattern of test_app_server_auth.py) ---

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
    sys.modules["torch"].nn = sys.modules["torch.nn"]
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
    # scipy's array-API compat probes `issubclass(x, torch.Tensor)` whenever
    # a module named torch is importable — it needs a real class, and a
    # version string some probes read.
    sys.modules["torch"].Tensor = type("Tensor", (), {})
    sys.modules["torch"].__version__ = "0.0.0-stub"


EMB_DIMS = 8


def _blob(n, cx, cy, seed):
    rng = np.random.default_rng(seed)
    return rng.normal((cx, cy), 1.0, size=(n, 2))


def _emb(seed):
    rng = np.random.default_rng(seed)
    v = rng.normal(0, 0.02, EMB_DIMS)
    v[0] += 1.0
    return [float(x) for x in v]


def _evict_pathless_stubs(prefixes):
    """Drop path-less ModuleType stubs left by earlier test modules (same
    contract as conftest.evict_pathless_shared_stubs, for other prefixes —
    e.g. the `sklearn` stub test_agentic_ui_actions installs, which would
    otherwise shadow the real package this fixture needs)."""
    for name in list(sys.modules):
        if not any(name == p or name.startswith(p + ".") for p in prefixes):
            continue
        mod = sys.modules[name]
        if getattr(mod, "__file__", None) is None and not hasattr(mod, "__path__"):
            del sys.modules[name]


@pytest.fixture(scope="module")
def world():
    from tests.conftest import evict_pathless_shared_stubs

    evict_pathless_shared_stubs()
    _evict_pathless_stubs(("sklearn",))

    os.environ.setdefault(
        "AUTH_SECRET", "convergence-suite-secret-0123456789abcdef0123456789ab"
    )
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
    os.environ.setdefault("EMBEDDING_PROVIDER", "openai")
    os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")

    _install_stubs()

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import shared.database.database as legacy_db
    from shared.database.database import Base, Dataset, Object, Reducer, ReducedObject

    # In-memory SQLite shared across the TestClient's worker threads.
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)
    old_session_local = legacy_db.SessionLocal
    legacy_db.SessionLocal = S  # get_database() reads this at call time

    # --- Seed: datasets, reducer, projected points -------------------------
    session = S()

    def mk_dataset(name, slug, public, settings, owner="1"):
        ds = Dataset(
            name=name, slug=slug, description="", owner_id=owner,
            owner_email="owner@example.com", public=public, data_type="csv",
            settings=settings,
        )
        session.add(ds)
        return ds

    ds_priv = mk_dataset("MIT Research", "conv-priv", False,
                         {"embedding_model": "model-x"})
    ds_pub = mk_dataset("HCL Problems", "conv-pub", True,
                        {"embedding_model": "model-x"})
    ds_other = mk_dataset("Other Model", "conv-other", True,
                          {"embedding_model": "model-y"})
    ds_v2 = mk_dataset("V2 Engine", "conv-v2", True,
                       {"engine": "v2", "embedding_model": "model-x"})
    ds_nored = mk_dataset("No Reducer", "conv-nored", True,
                          {"embedding_model": "model-x"})
    session.commit()

    # NOTE: leave projection_variant_metadata unset — explicitly passing None
    # would store JSON null instead of SQL NULL and get_primary_reducer's
    # IS NULL filter would miss it (production reducers are created without
    # the kwarg, e.g. ReducerTable.create_record).
    reducer = Reducer()
    reducer.datasets.append(ds_priv)
    reducer.datasets.append(ds_pub)
    reducer.datasets.append(ds_other)  # usable as a primary too
    session.add(reducer)
    session.commit()

    def seed_points(ds, n, seed):
        coords = _blob(n, 0.0, 0.0, seed)
        object_ids = []
        for i, (x, y) in enumerate(coords):
            obj = Object(
                title=f"{ds.slug} doc {i}", text="body", link=f"http://x/{ds.id}/{i}",
                embedding=_emb(seed * 1000 + i), dataset_id=ds.id,
            )
            session.add(obj)
            session.flush()
            session.add(ReducedObject(
                x=float(x), y=float(y), title=obj.title, object_id=obj.id,
                dataset_id=ds.id, reducer_id=reducer.id,
            ))
            object_ids.append(obj.id)
        return object_ids

    priv_ids = seed_points(ds_priv, 40, seed=1)
    pub_ids = seed_points(ds_pub, 40, seed=2)
    seed_points(ds_other, 15, seed=3)
    session.commit()

    # Dynamic metadata tables (addendum A1/A3): the primary carries a
    # readiness field, the overlay carries a value field + a company dedupe
    # column. One overlay row is left without a value to exercise the
    # missing-value policy. ds_other deliberately has NO metadata table.
    import sqlalchemy as sa

    dynamic_meta = sa.MetaData()
    mt_priv = sa.Table(
        f"metadata-table-{ds_priv.id}", dynamic_meta,
        sa.Column("object_id", sa.Integer),
        sa.Column("dataset_id", sa.Integer),
        sa.Column("trl", sa.Float),
        sa.Column("lab", sa.String),
    )
    mt_pub = sa.Table(
        f"metadata-table-{ds_pub.id}", dynamic_meta,
        sa.Column("object_id", sa.Integer),
        sa.Column("dataset_id", sa.Integer),
        sa.Column("value_usd", sa.Float),
        sa.Column("company", sa.String),
    )
    dynamic_meta.create_all(engine)
    session.execute(mt_priv.insert(), [
        {"object_id": oid, "dataset_id": ds_priv.id,
         "trl": float(1 + (i % 9)), "lab": f"lab{i % 3}"}
        for i, oid in enumerate(priv_ids)
    ])
    session.execute(mt_pub.insert(), [
        {"object_id": oid, "dataset_id": ds_pub.id,
         "value_usd": None if i == 0 else float((i + 1) * 1_000_000),
         "company": f"co{i % 5}"}
        for i, oid in enumerate(pub_ids)
    ])
    session.commit()

    priv_object_ids = {
        oid for (oid,) in session.query(Object.id).filter(Object.dataset_id == ds_priv.id)
    }
    pub_object_ids = {
        oid for (oid,) in session.query(Object.id).filter(Object.dataset_id == ds_pub.id)
    }

    # --- In-memory object storage + stubbed chat provider ------------------
    from shared.storage import operations as ops
    import shared.ai_client as ai

    blobs = {}
    orig_ops = (ops.file_exists, ops.get_file, ops.upload_file)
    ops.file_exists = lambda name: name in blobs
    ops.get_file = lambda name: blobs.get(name)

    def _upload(content, name, content_type, metadata=None, folder_path=None):
        blobs[name] = content.encode() if isinstance(content, str) else content
        return True

    ops.upload_file = _upload

    orig_ai = (ai.get_chat_completion_response, ai.get_chat_model)
    ai.get_chat_completion_response = (
        lambda **kw: '{"label": "LLM Label", "synthesis": "Synth."}'
    )
    ai.get_chat_model = lambda: "chat-stub"

    # --- Import the real app ------------------------------------------------
    for mod in list(sys.modules):
        if (
            mod == "utils" or mod.startswith("utils.")
            or mod == "format" or mod.startswith("format.")
        ):
            del sys.modules[mod]
    sys.path = [p for p in sys.path if "processing_server" not in p]
    sys.path.insert(0, os.path.join(REPO, "app_server"))

    main = importlib.import_module("main")

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)

    # Identity is driven per-test through a dependency override (the JWT
    # path itself is test_app_server_auth.py's subject).
    current = {"user": None}
    main.app.dependency_overrides[main.get_current_user] = lambda: current["user"]

    yield {
        "client": client,
        "current": current,
        "blobs": blobs,
        "priv": ds_priv.id,
        "pub": ds_pub.id,
        "other": ds_other.id,
        "v2": ds_v2.id,
        "nored": ds_nored.id,
        "priv_object_ids": priv_object_ids,
        "pub_object_ids": pub_object_ids,
    }

    main.app.dependency_overrides.pop(main.get_current_user, None)
    ops.file_exists, ops.get_file, ops.upload_file = orig_ops
    ai.get_chat_completion_response, ai.get_chat_model = orig_ai
    legacy_db.SessionLocal = old_session_local
    session.close()


def _as(world, user_id):
    world["current"]["user"] = (
        None if user_id is None else types.SimpleNamespace(id=user_id)
    )


def _get(world, primary, addl, **params):
    q = {"addl": addl, "grid": 32, "include_labels": False, **params}
    return world["client"].get(f"/dataset/{primary}/convergence", params=q)


# ---------------------------------------------------------------------------
# Auth matrix (owner / stranger / anon × primary / secondary)
# ---------------------------------------------------------------------------

def test_anon_private_primary_401(world):
    _as(world, None)
    r = _get(world, world["priv"], world["pub"])
    assert r.status_code == 401


def test_stranger_private_primary_401(world):
    _as(world, 2)
    r = _get(world, world["priv"], world["pub"])
    assert r.status_code == 401


def test_private_secondary_requires_owner(world):
    _as(world, None)
    assert _get(world, world["pub"], world["priv"]).status_code == 401
    _as(world, 2)
    assert _get(world, world["pub"], world["priv"]).status_code == 401
    _as(world, 1)  # owner of the private secondary
    assert _get(world, world["pub"], world["priv"]).status_code == 200


def test_owner_private_primary_200_with_shape(world):
    _as(world, 1)
    r = _get(world, world["priv"], world["pub"])
    assert r.status_code == 200
    body = r.json()
    assert body["primary_id"] == world["priv"]
    assert body["secondary_id"] == world["pub"]
    assert body["mode"] == "convergence"
    assert len(body["bounds"]) == 4
    assert body["grid"]["width"] == 32 and body["grid"]["height"] == 32
    assert len(body["grid"]["values"]) == 32 * 32
    assert max(body["grid"]["values"]) == pytest.approx(1.0)
    # Same blob, aligned embeddings → at least one convergence region, with
    # representative items drawn from the right datasets.
    assert body["regions"], "expected a convergence region for aligned blobs"
    region = body["regions"][0]
    assert {i["object_id"] for i in region["items_a"]} <= world["priv_object_ids"]
    assert {i["object_id"] for i in region["items_b"]} <= world["pub_object_ids"]
    assert region["label"] == "unlabeled region"  # include_labels=false


def test_anon_public_pair_200(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="density")
    assert r.status_code == 200


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------

def test_addl_equals_id_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["pub"])
    assert r.status_code == 422
    assert "itself" in r.json()["detail"]


def test_unknown_datasets_404(world):
    _as(world, None)
    assert _get(world, 999_999, world["pub"]).status_code == 404
    assert _get(world, world["pub"], 999_999).status_code == 404


def test_model_mismatch_422_names_models_and_suggests_density(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="convergence")
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "model-x" in detail and "model-y" in detail
    assert "density" in detail


def test_model_mismatch_gap_also_422(world):
    _as(world, None)
    assert _get(world, world["pub"], world["other"], mode="gap").status_code == 422


def test_model_mismatch_density_still_works(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="density")
    assert r.status_code == 200
    assert r.json()["mode"] == "density"


def test_v2_dataset_not_embedded_yet_422_and_no_layout_404(world, monkeypatch):
    """A v2 side is placed with the other side's layout model (ADR-078
    phase M; the Postgres-backed pairs are in test_v2_viewer_parity). This
    SQLite world has no v2 tables, so pin the two guard rails: a v2 overlay
    with no frozen space cannot be placed (422, never a mis-plotted field)
    and a v2 primary with no promoted layout is a 404."""
    import serving_v2

    monkeypatch.setattr(serving_v2, "_primary_space", lambda session, dataset_id: None)
    monkeypatch.setattr(serving_v2, "_promoted_projection", lambda session, dataset_id: None)
    monkeypatch.setattr(serving_v2, "content_stamp", lambda session, dataset_id: "0-0-0")
    _as(world, None)
    r = _get(world, world["pub"], world["v2"])
    assert r.status_code == 422, r.text
    assert "cannot be placed" in r.json()["detail"]
    r = _get(world, world["v2"], world["pub"])
    assert r.status_code == 404, r.text
    assert "no promoted layout" in r.json()["detail"]


def test_no_primary_reducer_404(world):
    _as(world, None)
    r = _get(world, world["nored"], world["pub"])
    assert r.status_code == 404
    assert "reducer" in r.json()["detail"].lower()


def test_grid_param_validation_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], grid=1000, mode="density")
    assert r.status_code == 422


def test_invalid_mode_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="bogus")
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Caching (file_exists → get_file short-circuit; force=true rewrite)
# ---------------------------------------------------------------------------

def test_cache_roundtrip_and_force(world):
    _as(world, 1)
    blobs = world["blobs"]
    blobs.clear()

    r1 = _get(world, world["priv"], world["pub"], mode="gap")
    assert r1.status_code == 200
    cache_key = r1.json()["cache_key"]
    assert cache_key.startswith("convergence/")
    assert cache_key in blobs

    # Poison the cached artifact: an identical request must be served from
    # the cache verbatim (compute is skipped entirely).
    sentinel = dict(r1.json())
    sentinel["computed_at"] = "1999-01-01T00:00:00Z"
    blobs[cache_key] = json.dumps(sentinel).encode()
    r2 = _get(world, world["priv"], world["pub"], mode="gap")
    assert r2.status_code == 200
    assert r2.json()["computed_at"] == "1999-01-01T00:00:00Z"

    # force=true bypasses and rewrites it.
    r3 = _get(world, world["priv"], world["pub"], mode="gap", force=True)
    assert r3.status_code == 200
    assert r3.json()["computed_at"] != "1999-01-01T00:00:00Z"
    assert json.loads(blobs[cache_key])["computed_at"] != "1999-01-01T00:00:00Z"


def test_different_params_use_different_cache_keys(world):
    _as(world, 1)
    k_gap = _get(world, world["priv"], world["pub"], mode="gap").json()["cache_key"]
    k_conv = _get(world, world["priv"], world["pub"]).json()["cache_key"]
    assert k_gap != k_conv


# ---------------------------------------------------------------------------
# LLM labels
# ---------------------------------------------------------------------------

def test_labels_come_from_the_chat_provider(world):
    _as(world, 1)
    r = world["client"].get(
        f"/dataset/{world['priv']}/convergence",
        params={"addl": world["pub"], "grid": 32, "include_labels": True},
    )
    assert r.status_code == 200
    region = r.json()["regions"][0]
    assert region["label"] == "LLM Label"
    assert region["synthesis"] == "Synth."


# ---------------------------------------------------------------------------
# Value/readiness weighting (addendum A1/A3)
# ---------------------------------------------------------------------------

def test_weight_param_invalid_json_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="density",
             weight_b="not json")
    assert r.status_code == 422
    assert "JSON object" in r.json()["detail"]


def test_weight_field_not_numeric_422_lists_numeric_fields(world):
    _as(world, 1)
    r = _get(
        world, world["priv"], world["pub"],
        weight_b=json.dumps({"field": "company"}),
    )
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "company" in detail and "value_usd" in detail


def test_weight_unknown_field_422(world):
    _as(world, 1)
    r = _get(
        world, world["priv"], world["pub"],
        weight_a=json.dumps({"field": "nope"}),
    )
    assert r.status_code == 422
    assert "trl" in r.json()["detail"]  # the available numeric field is named


def test_explicit_weighting_with_rank_by_value(world):
    _as(world, 1)
    r = _get(
        world, world["priv"], world["pub"], mode="gap",
        weight_b=json.dumps({
            "field": "value_usd", "transform": "log10",
            "kernel": {"type": "none"}, "dedupe_field": "company",
        }),
        rank_by="value",
    )
    assert r.status_code == 200
    body = r.json()
    assert body["rank_by"] == "value"
    assert body["weights"]["b"]["field"] == "value_usd"
    assert body["weights"]["a"] is None
    regions = body["regions"]
    assert regions
    ranks = [reg["rank_score"] for reg in regions]
    assert ranks == sorted(ranks, reverse=True)
    assert "total_value_usd" in regions[0]["stats_b"]
    assert regions[0]["stats_b"]["count"] > 0


def test_preset_opportunity_detects_both_fields(world):
    _as(world, 1)
    r = _get(world, world["priv"], world["pub"], preset="opportunity")
    assert r.status_code == 200
    body = r.json()
    assert body["warnings"] == []
    assert body["rank_by"] == "value_trl"
    assert body["weights"]["a"]["field"] == "trl"
    assert body["weights"]["a"]["kernel"]["type"] == "target"
    assert body["weights"]["b"]["field"] == "value_usd"
    assert body["weights"]["b"]["transform"] == "log10"
    assert body["weights"]["b"]["dedupe_field"] == "company"
    region = body["regions"][0]
    assert "median_trl" in region["stats_a"]
    assert "total_value_usd" in region["stats_b"]


def test_preset_falls_back_with_warnings_when_fields_missing(world):
    """ds_other has no metadata at all → both flagship fields are missing;
    the preset degrades to an unweighted result with warnings naming them."""
    _as(world, None)
    r = _get(world, world["other"], world["pub"], mode="density",
             preset="opportunity")
    assert r.status_code == 200
    body = r.json()
    # Side A (ds_other) lacks trl; side B (ds_pub) HAS value_usd.
    assert any("trl" in w for w in body["warnings"])
    assert body["weights"]["a"] is None
    assert body["weights"]["b"]["field"] == "value_usd"
    assert body["rank_by"] == "value"

    r2 = _get(world, world["pub"], world["other"], mode="density",
              preset="opportunity")
    body2 = r2.json()
    # Side B (ds_other) lacks value_usd → unweighted value side + warning,
    # and the rank default degrades to score.
    assert any("value_usd" in w for w in body2["warnings"])
    assert body2["weights"]["b"] is None
    assert body2["rank_by"] == "score"


def test_unknown_preset_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="density",
             preset="megabucks")
    assert r.status_code == 422


def test_invalid_rank_by_422(world):
    _as(world, None)
    r = _get(world, world["pub"], world["other"], mode="density",
             rank_by="size")
    assert r.status_code == 422


def test_weighted_and_unweighted_cache_keys_differ(world):
    _as(world, 1)
    unweighted = _get(world, world["priv"], world["pub"], mode="gap")
    weighted = _get(
        world, world["priv"], world["pub"], mode="gap",
        weight_b=json.dumps({"field": "value_usd", "transform": "log10",
                             "kernel": {"type": "none"}}),
    )
    assert unweighted.json()["cache_key"] != weighted.json()["cache_key"]


# ---------------------------------------------------------------------------
# displayed_dataset_ids auth gate on the QA endpoints (spec §5.1)
# ---------------------------------------------------------------------------

def test_qa_agent_displayed_ids_are_auth_checked(world):
    body = {"query": "q", "displayed_dataset_ids": [world["priv"]]}
    _as(world, None)
    r = world["client"].post(f"/dataset/{world['pub']}/qa-agent", json=body)
    assert r.status_code == 401
    _as(world, 2)
    r = world["client"].post(f"/dataset/{world['pub']}/qa-agent", json=body)
    assert r.status_code == 401


def test_qa_agent_displayed_ids_unknown_404(world):
    _as(world, None)
    r = world["client"].post(
        f"/dataset/{world['pub']}/qa-agent",
        json={"query": "q", "displayed_dataset_ids": [999_999]},
    )
    assert r.status_code == 404


def test_qa_agent_stream_displayed_ids_are_auth_checked(world):
    _as(world, 2)
    r = world["client"].post(
        f"/dataset/{world['pub']}/qa-agent-stream",
        json={"query": "q", "displayed_dataset_ids": [world["priv"]]},
    )
    assert r.status_code == 401

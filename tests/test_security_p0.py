"""P0 security remediation: ws tokens, serializer hardening, WS authorization.

No DB required. The WS authorization decision table runs the REAL
``_authorize_control_message`` function extracted from
processing_server/main.py source (importing that module wholesale would pull
the UMAP/HDBSCAN stack) — the function body is compiled verbatim with only
its two DB collaborators injected, so the logic under test is the shipped
logic, not a copy.
"""

import ast
import datetime
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("AUTH_SECRET", "test-secret-for-p0-suite-0123456789abcdef")

# The poller test imports the real parallel_processor, which imports the
# legacy shared.database (engine config resolved at import; connection is
# lazy). Provide a valid local config so import succeeds without a live DB.
for _k, _v in {
    "DB_LOCAL": "true",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_USER": "postgres",
    "DB_PASSWORD": "unused",
    "DB_NAME": "unused",
}.items():
    os.environ.setdefault(_k, _v)


# ─────────────────────────────────────────────────────────────────────
# shared/auth/ws_token.py
# ─────────────────────────────────────────────────────────────────────

def _ws_token_module():
    import importlib.util

    path = os.path.join(
        os.path.dirname(__file__), "..", "shared", "auth", "ws_token.py"
    )
    spec = importlib.util.spec_from_file_location("ws_token_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ws_token_roundtrip_and_rejections():
    import jwt as pyjwt

    m = _ws_token_module()
    secret = os.environ["AUTH_SECRET"]

    token = m.mint_ws_control_token("42")
    assert m.verify_ws_control_token(token) == "42"

    svc = m.mint_ws_control_token("service:app-server")
    assert m.verify_ws_control_token(svc) == "service:app-server"

    # Tampered signature.
    assert m.verify_ws_control_token(token + "x") is None
    # Missing / wrong types.
    assert m.verify_ws_control_token(None) is None
    assert m.verify_ws_control_token("") is None
    assert m.verify_ws_control_token(12345) is None
    # Wrong audience.
    now = datetime.datetime.now(datetime.timezone.utc)
    wrong_aud = pyjwt.encode(
        {"sub": "42", "aud": "not-ws", "exp": now + datetime.timedelta(minutes=5)},
        secret,
        algorithm="HS256",
    )
    assert m.verify_ws_control_token(wrong_aud) is None
    # Expired.
    expired = pyjwt.encode(
        {
            "sub": "42",
            "aud": m.WS_CONTROL_AUDIENCE,
            "exp": now - datetime.timedelta(minutes=5),
        },
        secret,
        algorithm="HS256",
    )
    assert m.verify_ws_control_token(expired) is None
    # Signed with a different secret.
    forged = pyjwt.encode(
        {
            "sub": "42",
            "aud": m.WS_CONTROL_AUDIENCE,
            "exp": now + datetime.timedelta(minutes=5),
        },
        "other-secret",
        algorithm="HS256",
    )
    assert m.verify_ws_control_token(forged) is None
    # A NextAuth-style session JWT (no audience) must NOT work as a control
    # token — the dedicated audience is what prevents cross-use.
    session_jwt = pyjwt.encode(
        {"sub": "42", "exp": now + datetime.timedelta(minutes=5)},
        secret,
        algorithm="HS256",
    )
    assert m.verify_ws_control_token(session_jwt) is None


def test_ws_token_mint_requires_secret(monkeypatch):
    m = _ws_token_module()
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        m.mint_ws_control_token("42")
    assert m.verify_ws_control_token("anything") is None


# ─────────────────────────────────────────────────────────────────────
# app_server/utils/dict_utils.py — serializer hardening
# ─────────────────────────────────────────────────────────────────────

def _dict_utils():
    import importlib.util

    path = os.path.join(
        os.path.dirname(__file__), "..", "app_server", "utils", "dict_utils.py"
    )
    spec = importlib.util.spec_from_file_location("dict_utils_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ROW = {
    "id": 7,
    "name": "ds",
    "slug": "ds",
    "api_key": "sk-super-secret",
    "password": "hunter2",
    "webhook_secret": "whsec_abc",
    "auth_secret_ciphertext": "enc::blob",
    "auth_secret_name": "legacy-pointer",
    "public": True,
    "settings": {
        "topic_mode": "top_down",
        "openai_api_key": "sk-user-key",
        "anthropic_api_key": "sk-ant-key",
        "azure_openai_api_key": "az-key",
        "cohere_api_key": "co-key",
        "huggingface_api_token": "hf-key",
        "clustering_method": "hdbscan",
    },
}


def test_public_mapping_strips_all_secret_columns():
    du = _dict_utils()
    out = du.public_mapping_to_dict(ROW)
    for key in (
        "api_key",
        "password",
        "webhook_secret",
        "auth_secret_ciphertext",
        "auth_secret_name",
    ):
        assert key not in out, key
    # Non-secret fields survive.
    assert out["id"] == 7 and out["public"] is True


def test_public_mapping_redacts_settings_secrets_keeps_rest():
    du = _dict_utils()
    out = du.public_mapping_to_dict(ROW)
    settings = out["settings"]
    for key in (
        "openai_api_key",
        "anthropic_api_key",
        "azure_openai_api_key",
        "cohere_api_key",
        "huggingface_api_token",
    ):
        assert key not in settings, key
    assert settings["topic_mode"] == "top_down"
    assert settings["clustering_method"] == "hdbscan"


def test_public_mapping_tolerates_non_dict_settings():
    du = _dict_utils()
    out = du.public_mapping_to_dict({**ROW, "settings": None})
    assert out["settings"] is None
    out = du.public_mapping_to_dict({**ROW, "settings": "legacy-string"})
    assert out["settings"] == "legacy-string"


def test_redaction_matches_schema_secret_keys():
    """The redaction set must cover every secret-flagged PipelineSettings
    field — a new secret field added to the schema must never leak through
    the serializer."""
    du = _dict_utils()
    from shared.ai_client.settings_schema import secret_keys

    poisoned = {**ROW, "settings": {k: "LEAK" for k in secret_keys()}}
    out = du.public_mapping_to_dict(poisoned)
    assert out["settings"] == {}


# ─────────────────────────────────────────────────────────────────────
# processing_server WS control authorization — real function, extracted
# ─────────────────────────────────────────────────────────────────────

def _load_authorize(dataset_lookup):
    """Compile _authorize_control_message + its verb-set constants verbatim
    from processing_server/main.py, injecting only the two DB collaborators."""
    src_path = os.path.join(
        os.path.dirname(__file__), "..", "processing_server", "main.py"
    )
    tree = ast.parse(open(src_path).read())
    wanted = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", None) in ("_DATASET_MUTATION_VERBS", "_CONTROL_VERBS")
            for t in node.targets
        ):
            wanted.append(node)
        if (
            isinstance(node, ast.FunctionDef)
            and node.name == "_authorize_control_message"
        ):
            wanted.append(node)
    assert len(wanted) == 3, "expected 2 constants + 1 function in main.py"

    class _StubTable:
        def get_record_by_id(self, session, dataset_id):
            return dataset_lookup(dataset_id)

    class _StubSessionCtx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def close(self):
            pass

    namespace = {
        "get_database": lambda: iter([_StubSessionCtx()]),
        "DatasetTable": _StubTable,
    }
    module = ast.Module(body=wanted, type_ignores=[])
    exec(compile(module, src_path, "exec"), namespace)
    return namespace["_authorize_control_message"]


class _DS:
    def __init__(self, owner_id):
        self.owner_id = owner_id


def _mint(sub):
    return _ws_token_module().mint_ws_control_token(sub)


@pytest.mark.parametrize("verb", ["updateClusterList", "updateKMeans", "rerunUMAP"])
def test_ws_mutations_full_decision_table(verb):
    datasets = {1: _DS(owner_id="42"), 2: _DS(owner_id="777")}
    authorize = _load_authorize(lambda ds_id: datasets.get(ds_id))

    # No token → rejected.
    assert authorize({"type": verb, "dataset_id": 1}) is not None
    # Garbage token → rejected.
    assert authorize({"type": verb, "dataset_id": 1, "token": "junk"}) is not None
    # Valid token, wrong owner → rejected.
    assert (
        authorize({"type": verb, "dataset_id": 2, "token": _mint("42")}) is not None
    )
    # Valid token, unknown dataset → rejected.
    assert (
        authorize({"type": verb, "dataset_id": 999, "token": _mint("42")}) is not None
    )
    # Service identity may never mutate datasets.
    assert (
        authorize({"type": verb, "dataset_id": 1, "token": _mint("service:app-server")})
        is not None
    )
    # Valid token, owner → allowed.
    assert authorize({"type": verb, "dataset_id": 1, "token": _mint("42")}) is None


def test_ws_status_probe_requires_any_valid_token():
    authorize = _load_authorize(lambda ds_id: None)
    assert authorize({"type": "getProcessorStatus"}) is not None
    assert authorize({"type": "getProcessorStatus", "token": "junk"}) is not None
    # Any valid identity — user or service — may read status.
    assert authorize({"type": "getProcessorStatus", "token": _mint("42")}) is None
    assert (
        authorize({"type": "getProcessorStatus", "token": _mint("service:app-server")})
        is None
    )


# ─────────────────────────────────────────────────────────────────────
# Legacy poller must skip v2 datasets (parallel_processor)
# ─────────────────────────────────────────────────────────────────────

def test_legacy_poller_skips_v2_datasets(monkeypatch):
    """Import the real parallel_processor with its three heavy imports
    stubbed (algorithmic mirror, email tasks, dataset_processor — none are
    touched by the pending-scan path) and verify a v2-flagged dataset is
    never submitted while a legacy one is."""
    import asyncio
    import importlib

    repo = os.path.join(os.path.dirname(__file__), "..")
    sys.path.insert(0, os.path.join(repo, "processing_server"))

    for name in (
        "algorithmic_mirror",
        "algorithmic_mirror.algorithmic_preprocessing_pipeline",
        "shared.email_tasks.main",
        "dataset_processor",
    ):
        mod = types.ModuleType(name)
        for attr in (
            "algorithmic_preprocessing_pipeline",
            "send_success_email",
            "send_error_email",
            "process_queue",
            "send_progress_update",
        ):
            setattr(mod, attr, lambda *a, **k: None)
        monkeypatch.setitem(sys.modules, name, mod)

    pp = importlib.import_module("parallel_processor")

    class _FakeDS:
        def __init__(self, id, settings, status="pending"):
            self.id = id
            self.settings = settings
            self.status = status

    legacy_ds = _FakeDS(1, {"topic_mode": "top_down"})
    v2_ds = _FakeDS(2, {"engine": "v2"})
    none_settings_ds = _FakeDS(3, None)

    class _FakeTable:
        def get_all_paused_records(self, s):
            return []

        def get_all_pending_records(self, s):
            return [legacy_ds, v2_ds, none_settings_ds]

    class _FakeSessionCtx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pp, "DatasetTable", _FakeTable)
    monkeypatch.setattr(pp, "get_database", lambda: iter([_FakeSessionCtx()]))

    processor = pp.ParallelDatasetProcessor()
    submitted = []

    async def fake_submit(dataset_id):
        submitted.append(dataset_id)
        return True

    processor.submit_dataset_for_processing = fake_submit

    # asyncio.run, not get_event_loop().run_until_complete: on 3.11+ (and
    # depending on what earlier-collected tests did to the loop) there is no
    # current loop in the main thread and get_event_loop() raises.
    count = asyncio.run(processor.process_pending_datasets())
    assert submitted == [1, 3]  # legacy + null-settings, never the v2 dataset
    assert count == 2

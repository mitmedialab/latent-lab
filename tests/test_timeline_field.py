"""Server side of the timeline-field mapping (ADR-075).

Pins, without a database:

* the field classification heuristic in ``app_server/timeline_field.py``
  against the SHARED fixture ``tests/fixtures/timeline_field_cases.json``
  (the client's TypeScript twin consumes a byte-identical vendored copy —
  the parity test below keeps the two files in sync);
* the raw-column splitting that mirrors ``get_metadata_fields_for_dataset``;
* the ``PipelineSettings.timeline_field`` normalizer;
* the capabilities payload the chat agent sees (``_timeline_capabilities``
  and the real ``_build_capabilities`` on a scripted fake session) and the
  ``set_timeline_range`` / ``play_timeline`` handlers in numeric mode.

Heavy deps of ``agentic_qa`` (sklearn, shared.*) are stubbed with the same
attribute-preserving stand-ins as ``test_agentic_ui_actions.py`` (guarded,
so whichever file is collected first wins and both keep working).
"""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import os
import sys
import types
from datetime import datetime, timezone
from unittest import mock

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_SERVER = os.path.join(REPO_ROOT, "app_server")
FIXTURE = os.path.join(REPO_ROOT, "tests", "fixtures", "timeline_field_cases.json")
VENDORED_FIXTURE = os.path.join(
    REPO_ROOT, "client", "src", "utils", "__tests__", "fixtures",
    "timeline_field_cases.json",
)


# --- Lightweight stubs for agentic_qa's heavy imports -----------------------
# Same shapes as test_agentic_ui_actions.py; installed only when absent.

def _stub(name: str, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


if "sklearn" not in sys.modules:
    _stub("sklearn")
    _stub("sklearn.metrics")
    _stub("sklearn.metrics.pairwise", cosine_similarity=lambda a, b: [[1.0]])

for _mod in (
    "shared", "shared.ai_client", "shared.ai_client.agent",
    "shared.ai_client.tools", "shared.database", "shared.database.object_table",
    "shared.utils", "shared.utils.logging",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = types.ModuleType(_mod)

_ai = sys.modules["shared.ai_client"]
for _name, _val in (
    ("get_chat_client", lambda: None),
    ("get_chat_model", lambda: "stub"),
    ("get_embedding_response", lambda **kw: []),
    ("get_embedding_model", lambda: "stub"),
):
    if not hasattr(_ai, _name):
        setattr(_ai, _name, _val)


class _Flex:
    def __init__(self, *a, **kw):
        pass


class _ToolSpec:
    def __init__(self, name, description, input_schema):
        self.name = name
        self.description = description
        self.input_schema = input_schema


class _ToolCall:
    def __init__(self, id, name, input):
        self.id = id
        self.name = name
        self.input = input


class _ToolResult:
    def __init__(self, tool_call_id, content, is_error=False):
        self.tool_call_id = tool_call_id
        self.content = content
        self.is_error = is_error


for _modname, _attrs in (
    ("shared.ai_client.agent", {"AgentResult": _Flex, "run_agent_loop": lambda *a, **kw: None}),
    ("shared.ai_client.tools", {"ToolCall": _ToolCall, "ToolResult": _ToolResult, "ToolSpec": _ToolSpec}),
    ("shared.database", {"ClusterLabel": _Flex, "Dataset": _Flex, "Object": _Flex}),
    ("shared.database.object_table", {"ObjectTable": _Flex}),
    ("shared.utils.logging", {"get_logger": lambda: __import__("logging").getLogger()}),
):
    for _k, _v in _attrs.items():
        if not hasattr(sys.modules[_modname], _k):
            setattr(sys.modules[_modname], _k, _v)

# ---------------------------------------------------------------------------

if APP_SERVER not in sys.path:
    sys.path.insert(0, APP_SERVER)

import agentic_qa  # noqa: E402
import timeline_field as tf  # noqa: E402
from timeline_field import (  # noqa: E402
    classify_field_values,
    classify_raw_column,
    parse_date_value,
    resolve_timeline_capabilities,
    year_to_epoch_ms,
)


def _utc_year(ms: float) -> int:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).year


def _load_cases():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


CASES = _load_cases()


# --- shared fixture: heuristic parity with the client -----------------------

def test_fixture_is_well_formed():
    assert CASES, "fixture must not be empty"
    names = [c["name"] for c in CASES]
    assert len(names) == len(set(names)), "case names must be unique"
    for c in CASES:
        assert set(c) == {"name", "is_numeric", "values", "expect"}, c["name"]
        assert isinstance(c["is_numeric"], bool)
        assert isinstance(c["values"], list)
        e = c["expect"]
        if e is None:
            continue
        assert {"kind", "mode", "count", "all_integers"} <= set(e), c["name"]
        assert e["kind"] in ("date", "year", "number")
        assert e["mode"] == ("numeric" if e["kind"] == "number" else "date")
        if e["kind"] == "number":
            assert {"min", "max"} <= set(e), c["name"]
        else:
            assert {"min_year", "max_year"} <= set(e), c["name"]


def test_fixture_covers_required_shapes():
    """The task's required coverage list, spelled out so a trimmed fixture
    fails loud."""
    by_name = {c["name"]: c for c in CASES}
    assert by_name["integers_outside_year_range_user_bug_shape"]["values"] == [202, 2026]
    kinds = {(c["expect"] or {}).get("kind") for c in CASES}
    assert {"date", "year", "number", None} <= kinds
    assert by_name["exactly_80_percent_dates"]["expect"] is not None
    assert by_name["sixty_percent_dates"]["expect"] is None
    assert by_name["single_date_duplicated"]["expect"] is None
    assert by_name["single_numeric_value_repeated"]["expect"] is None
    assert by_name["plain_text"]["expect"] is None
    assert "" in by_name["dates_with_empty_and_whitespace_strings"]["values"]
    assert max(by_name["large_integer_ids"]["values"]) > 2**31


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_fixture_case(case):
    result = classify_field_values(case["values"], case["is_numeric"])
    expect = case["expect"]
    if expect is None:
        assert result is None
        return
    assert result is not None, case["name"]
    assert result["kind"] == expect["kind"]
    assert result["mode"] == expect["mode"]
    assert result["count"] == expect["count"]
    assert result["all_integers"] is expect["all_integers"]
    assert result["max"] > result["min"]
    assert result["count"] <= result["total"]
    if "min_year" in expect:
        assert _utc_year(result["min"]) == expect["min_year"]
        assert _utc_year(result["max"]) == expect["max_year"]
    if "min" in expect:
        assert result["min"] == expect["min"]
        assert result["max"] == expect["max"]


def test_vendored_client_fixture_is_byte_identical():
    if not os.path.isfile(VENDORED_FIXTURE):
        pytest.skip("client fixture not vendored (yet)")
    with open(FIXTURE, "rb") as a, open(VENDORED_FIXTURE, "rb") as b:
        assert a.read() == b.read(), (
            "tests/fixtures/timeline_field_cases.json and the client copy at "
            "client/src/utils/__tests__/fixtures/ drifted — cp one over the other."
        )


# --- classification details --------------------------------------------------

def test_year_kind_slider_values_are_jan_1_utc():
    r = classify_field_values([1999, 2026], True)
    assert r["kind"] == "year"
    assert r["min"] == year_to_epoch_ms(1999)
    assert r["max"] == year_to_epoch_ms(2026)
    assert r["total"] == 2


def test_year_to_epoch_ms_matches_spec_formula():
    for y in (1000, 1969, 1970, 1999, 2026, 2999):
        spec = int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        assert year_to_epoch_ms(y) == spec


def test_parse_date_value_units_and_truncation():
    assert parse_date_value("2020-01-01") == year_to_epoch_ms(2020)
    assert parse_date_value("2020-01-01T00:00:00Z") == year_to_epoch_ms(2020)
    # Offsets are honored; naive strings are UTC.
    assert parse_date_value("2020-01-01T02:00:00+02:00") == year_to_epoch_ms(2020)
    # Sub-millisecond precision is truncated like JS Date.parse.
    assert parse_date_value("2020-01-01T00:00:00.123456Z") == year_to_epoch_ms(2020) + 123
    assert parse_date_value("apple") is None
    assert parse_date_value("") is None
    assert parse_date_value("   ") is None
    assert parse_date_value(None) is None


def test_unparseable_dates_are_omitted_not_fatal():
    r = classify_field_values(
        ["2020-01-10", "2021-01-10", "2022-01-10", "2023-01-10", "not a date"], False
    )
    assert r is not None
    assert r["count"] == 4 and r["total"] == 5


def test_numeric_non_finite_values_are_skipped():
    r = classify_field_values([1.0, float("nan"), float("inf"), 3.0], True)
    assert r["count"] == 2 and r["total"] == 2
    assert r["kind"] == "number"


def test_numeric_junk_values_are_skipped():
    r = classify_field_values([1, "x", None, 5], True)
    assert r["count"] == 2 and r["min"] == 1 and r["max"] == 5


# --- raw column splitting (mirrors get_metadata_fields_for_dataset) --------

def test_raw_column_any_numeric_makes_it_numeric():
    r = classify_raw_column(["2001", "2005", "apple", None, "", "nan", "inf"])
    assert r is not None
    assert r["kind"] == "year" and r["count"] == 2


def test_raw_column_user_bug_shape():
    r = classify_raw_column(["202", "2026"])
    assert r["kind"] == "number" and r["mode"] == "numeric"
    assert r["min"] == 202 and r["max"] == 2026


def test_raw_column_categorical_trims_and_skips_null_tokens():
    r = classify_raw_column(["2020-06-15", " 2021-06-15 ", "", None, "NULL", "None", "nan", "  "])
    assert r is not None
    assert r["kind"] == "date" and r["count"] == 2 and r["total"] == 2
    assert _utc_year(r["min"]) == 2020 and _utc_year(r["max"]) == 2021


def test_raw_column_datetime_objects_are_dates():
    r = classify_raw_column([datetime(2020, 1, 1), datetime(2022, 7, 4, 12, 30)])
    assert r["kind"] == "date"
    assert r["min"] == year_to_epoch_ms(2020)


def test_raw_column_empty_or_all_null_is_ineligible():
    assert classify_raw_column([]) is None
    assert classify_raw_column([None, "", "null", "nan"]) is None
    assert classify_raw_column(["apple", "banana"]) is None


# --- resolve_timeline_capabilities ------------------------------------------

class _NoBindSession:
    bind = None


def test_resolve_rejects_bad_names_without_touching_db():
    session = mock.MagicMock()
    for name in (None, "", "   ", "object_id", "dataset_id", "sisters"):
        assert resolve_timeline_capabilities(session, 1, name) is None
    session.execute.assert_not_called()


def test_resolve_never_raises():
    class _Boom:
        @property
        def bind(self):
            raise RuntimeError("no db")

    assert resolve_timeline_capabilities(_Boom(), 1, "year") is None
    # An unreflectable table / missing column also yields None.
    assert resolve_timeline_capabilities(_NoBindSession(), 1, "year") is None


def test_resolve_end_to_end_on_sqlite():
    pytest.importorskip("sqlite3")
    sa = pytest.importorskip("sqlalchemy")
    from sqlalchemy.orm import Session

    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    table = sa.Table(
        "metadata-table-7", meta,
        sa.Column("object_id", sa.Integer, primary_key=True),
        sa.Column("dataset_id", sa.Integer),
        sa.Column("year", sa.String),
        sa.Column("score", sa.Float),
        sa.Column("label", sa.String),
    )
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(table.insert(), [
            {"object_id": 1, "dataset_id": 7, "year": "1999", "score": 0.5, "label": "apple"},
            {"object_id": 2, "dataset_id": 7, "year": "2005", "score": 9.5, "label": "banana"},
            {"object_id": 3, "dataset_id": 7, "year": None, "score": None, "label": None},
        ])
    with Session(engine) as session:
        year = resolve_timeline_capabilities(session, 7, "year")
        assert year["field"] == "year"
        assert year["kind"] == "year" and year["mode"] == "date"
        assert year["count"] == 2 and _utc_year(year["max"]) == 2005

        score = resolve_timeline_capabilities(session, 7, " score ")
        assert score["field"] == "score" and score["kind"] == "number"
        assert score["min"] == 0.5 and score["max"] == 9.5
        assert score["all_integers"] is False

        assert resolve_timeline_capabilities(session, 7, "label") is None  # not dates
        assert resolve_timeline_capabilities(session, 7, "missing") is None
        assert resolve_timeline_capabilities(session, 8, "year") is None  # no table


# --- PipelineSettings.timeline_field normalizer -----------------------------

@pytest.fixture(scope="module")
def schema():
    """Load the canonical schema file directly (same trick as
    test_pipeline_settings_schema.py) so the real ``shared`` package — which
    connects to a DB at import — stays out of the picture."""
    pytest.importorskip("pydantic")
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings_schema"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_timeline_field_default_is_none(schema):
    m = schema.PipelineSettings.model_validate({})
    assert m.timeline_field is None
    assert "timeline_field" not in m.model_dump(exclude_none=True)


def test_timeline_field_strips_whitespace(schema):
    m = schema.PipelineSettings(timeline_field="  year ")
    assert m.timeline_field == "year"
    assert m.model_dump(exclude_none=True) == {"timeline_field": "year"}


@pytest.mark.parametrize("raw", [None, "", "   ", "\t\n"])
def test_timeline_field_empty_means_builtin_date(schema, raw):
    assert schema.PipelineSettings(timeline_field=raw).timeline_field is None


def test_timeline_field_rejects_non_strings(schema):
    with pytest.raises(TypeError):
        schema.PipelineSettings(timeline_field=12)
    with pytest.raises(TypeError):
        schema.PipelineSettings(timeline_field=["year"])


def test_timeline_field_length_cap(schema):
    schema.PipelineSettings(timeline_field="x" * 255)
    with pytest.raises(Exception):  # pydantic.ValidationError
        schema.PipelineSettings(timeline_field="x" * 256)


def test_timeline_field_round_trips(schema):
    m = schema.PipelineSettings.model_validate({"timeline_field": " published_at "})
    again = schema.PipelineSettings.model_validate(m.model_dump(exclude_none=True))
    assert again.timeline_field == "published_at"
    assert "timeline_field" in schema.PipelineSettings.model_json_schema()["properties"]
    assert "timeline_field" not in schema.secret_keys()


def test_vendored_mcp_schema_has_timeline_field():
    vendored = os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "settings_schema.py")
    with open(vendored, encoding="utf-8") as f:
        assert "timeline_field" in f.read()


# --- update_dataset_settings wiring (static; main.py is too heavy to import)

def test_update_dataset_settings_normalizes_timeline_field():
    path = os.path.join(APP_SERVER, "main.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    tree = ast.parse(src)
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "update_dataset_settings"
    )
    body = ast.get_source_segment(src, fn)
    assert '"timeline_field" in body' in body
    assert "PipelineSettings(" in body
    assert "status_code=422" in body
    # None must be MERGED (reset to built-in date), never dropped.
    assert '{**body, "timeline_field": normalized_timeline_field}' in body


# --- agent capabilities -----------------------------------------------------

D1 = datetime(2020, 1, 1, tzinfo=timezone.utc)
D2 = datetime(2021, 1, 1, tzinfo=timezone.utc)
MS1, MS2 = int(D1.timestamp() * 1000), int(D2.timestamp() * 1000)

RESOLVED_NUMERIC = {
    "field": "score", "kind": "number", "mode": "numeric",
    "min": 0.5, "max": 9.5, "count": 2, "total": 2, "all_integers": False,
}
RESOLVED_YEAR = {
    "field": "year", "kind": "year", "mode": "date",
    "min": float(year_to_epoch_ms(1999)), "max": float(year_to_epoch_ms(2026)),
    "count": 2, "total": 2, "all_integers": True,
}


def test_timeline_capabilities_legacy_dates():
    out = agentic_qa._timeline_capabilities(None, None, D1, D2, None, None)
    assert out == {
        "has_dates": True,
        "timeline_mode": "date",
        "date_range": {"min": MS1, "max": MS2},
        "timeline_field": None,
        "timeline_field_kind": None,
        "autoplay_supported": True,
    }


def test_timeline_capabilities_legacy_ids():
    out = agentic_qa._timeline_capabilities(None, None, None, None, 5, 900)
    assert out["timeline_mode"] == "id"
    assert out["has_dates"] is False and out["autoplay_supported"] is False
    assert out["date_range"] == {"min": 5, "max": 900}
    assert out["timeline_field"] is None
    # Empty dataset: ids default to 0.
    assert agentic_qa._timeline_capabilities(None, None, None, None, None, None)["date_range"] == {"min": 0, "max": 0}


def test_timeline_capabilities_numeric_field_overrides_dates():
    out = agentic_qa._timeline_capabilities("score", RESOLVED_NUMERIC, D1, D2, None, None)
    assert out["timeline_mode"] == "numeric"
    assert out["has_dates"] is False
    assert out["autoplay_supported"] is True
    assert out["timeline_field"] == "score"
    assert out["timeline_field_kind"] == "number"
    # ints that still cover the whole value range (floor / ceil).
    assert out["date_range"] == {"min": 0, "max": 10}
    assert all(isinstance(v, int) for v in out["date_range"].values())


def test_timeline_capabilities_year_field_is_date_mode():
    out = agentic_qa._timeline_capabilities("year", RESOLVED_YEAR, None, None, 1, 10)
    assert out["timeline_mode"] == "date" and out["has_dates"] is True
    assert out["autoplay_supported"] is True
    assert out["timeline_field"] == "year" and out["timeline_field_kind"] == "year"
    assert out["date_range"] == {"min": year_to_epoch_ms(1999), "max": year_to_epoch_ms(2026)}


def test_timeline_capabilities_unresolvable_field_falls_back():
    out = agentic_qa._timeline_capabilities("ghost", None, D1, D2, None, None)
    assert out["timeline_mode"] == "date" and out["timeline_field"] is None
    out = agentic_qa._timeline_capabilities("ghost", {"mode": "weird", "min": 0, "max": 1}, None, None, 1, 2)
    assert out["timeline_mode"] == "id" and out["timeline_field"] is None


def test_dataset_timeline_field_survives_missing_model():
    # Under the stubbed `shared.database` the lazy import fails → None.
    assert agentic_qa._dataset_timeline_field(mock.MagicMock(), 1) is None


# _build_capabilities on a scripted fake session: query results are consumed
# in the order the function issues them (dates → ids → 3 cluster-method
# probes → topic labels). `_metadata_fields` reflects against `bind=None`,
# which yields no columns and no queries.

class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *a, **k):
        return self

    def distinct(self):
        return self

    def limit(self, n):
        return self

    def first(self):
        return self._result

    def all(self):
        return list(self._result) if isinstance(self._result, list) else []


class _FakeSession:
    bind = None

    def __init__(self, results):
        self._results = list(results)

    def query(self, *cols):
        return _FakeQuery(self._results.pop(0))


@pytest.fixture
def orm_stubs(monkeypatch):
    monkeypatch.setattr(agentic_qa, "Object", mock.MagicMock())
    monkeypatch.setattr(agentic_qa, "ClusterLabel", mock.MagicMock())
    monkeypatch.setattr(agentic_qa, "func", types.SimpleNamespace(min=lambda c: c, max=lambda c: c))


def test_build_capabilities_without_timeline_field(orm_stubs, monkeypatch):
    monkeypatch.setattr(agentic_qa, "_dataset_timeline_field", lambda s, d: None)
    resolver = mock.MagicMock()
    monkeypatch.setattr(agentic_qa, "resolve_timeline_capabilities", resolver)
    session = _FakeSession([(D1, D2), None, None, None, []])
    caps = agentic_qa._build_capabilities(session, 1)
    resolver.assert_not_called()
    assert caps["timeline_mode"] == "date" and caps["has_dates"] is True
    assert caps["date_range"] == {"min": MS1, "max": MS2}
    assert caps["timeline_field"] is None and caps["timeline_field_kind"] is None
    assert caps["autoplay_supported"] is True


def test_build_capabilities_numeric_timeline_field(orm_stubs, monkeypatch):
    monkeypatch.setattr(agentic_qa, "_dataset_timeline_field", lambda s, d: "score")
    calls = []

    def _resolve(session, dataset_id, field):
        calls.append((dataset_id, field))
        return dict(RESOLVED_NUMERIC)

    monkeypatch.setattr(agentic_qa, "resolve_timeline_capabilities", _resolve)
    session = _FakeSession([(None, None), (5, 900), None, None, None, []])
    caps = agentic_qa._build_capabilities(session, 42)
    assert calls == [(42, "score")]
    assert caps["timeline_mode"] == "numeric"
    assert caps["has_dates"] is False
    assert caps["autoplay_supported"] is True
    assert caps["date_range"] == {"min": 0, "max": 10}
    assert caps["timeline_field"] == "score"
    assert caps["timeline_field_kind"] == "number"
    # Untouched parts of the payload still come through.
    assert caps["embedding_model"] == "stub"
    assert caps["color_by_options"][:3] == ["group", "cluster", "cluster_topic"]


def test_build_capabilities_unresolvable_field_keeps_legacy(orm_stubs, monkeypatch):
    monkeypatch.setattr(agentic_qa, "_dataset_timeline_field", lambda s, d: "ghost")
    monkeypatch.setattr(agentic_qa, "resolve_timeline_capabilities", lambda *a: None)
    session = _FakeSession([(None, None), (5, 900), None, None, None, []])
    caps = agentic_qa._build_capabilities(session, 1)
    assert caps["timeline_mode"] == "id"
    assert caps["date_range"] == {"min": 5, "max": 900}
    assert caps["timeline_field"] is None
    assert caps["autoplay_supported"] is False


# --- tool handlers in numeric mode ------------------------------------------

def _caps_numeric():
    return {
        "has_dates": False, "timeline_mode": "numeric",
        "date_range": {"min": 0, "max": 10},
        "timeline_field": "score", "timeline_field_kind": "number",
        "metadata_fields": [], "color_by_options": [], "size_by_options": ["none"],
        "cluster_methods": [], "topics": [], "embedding_model": "stub",
        "metadata_filters_supported": False, "autoplay_supported": True,
        "semantic_axes_supported": True,
    }


def _caps_ids():
    caps = _caps_numeric()
    caps.update({
        "timeline_mode": "id", "date_range": {"min": 1, "max": 1000},
        "timeline_field": None, "timeline_field_kind": None, "autoplay_supported": False,
    })
    return caps


def _call(dispatch, name, args):
    return dispatch(_ToolCall(id="t1", name=name, input=args))


def test_set_timeline_range_accepts_numeric_field_values(monkeypatch):
    monkeypatch.setattr(agentic_qa, "_build_capabilities", lambda s, d: _caps_numeric())
    specs, dispatch, cited, ui_actions = agentic_qa.build_qa_tools(1, session=None)
    result = _call(dispatch, "set_timeline_range", {"start": 0.5, "end": 9.5})
    assert not result.is_error and result.content.startswith("ok:")
    assert ui_actions[-1]["type"] == "set_timeline_range"
    assert ui_actions[-1]["start"] == 0.5 and ui_actions[-1]["end"] == 9.5
    # Integral numbers come back as ints; junk names the field's units.
    result = _call(dispatch, "set_timeline_range", {"start": 2, "end": 8})
    assert ui_actions[-1]["start"] == 2 and isinstance(ui_actions[-1]["start"], int)
    result = _call(dispatch, "set_timeline_range", {"start": "wide", "end": 8})
    assert result.is_error or result.content.startswith("Error")
    assert "'score'" in result.content


def test_play_timeline_animates_numeric_timeline(monkeypatch):
    monkeypatch.setattr(agentic_qa, "_build_capabilities", lambda s, d: _caps_numeric())
    specs, dispatch, cited, ui_actions = agentic_qa.build_qa_tools(1, session=None)
    result = _call(dispatch, "play_timeline", {})
    assert not result.is_error and result.content.startswith("ok:")
    assert ui_actions == [{
        "type": "play_timeline", "start": 0, "end": 10,
        "rationale": "Animating the map through time.",
    }]


def test_play_timeline_refuses_without_autoplay_support(monkeypatch):
    monkeypatch.setattr(agentic_qa, "_build_capabilities", lambda s, d: _caps_ids())
    specs, dispatch, cited, ui_actions = agentic_qa.build_qa_tools(1, session=None)
    result = _call(dispatch, "play_timeline", {})
    assert "cannot animate" in result.content
    assert ui_actions == []
    # set_timeline_range still works in id mode, with integer row ids.
    result = _call(dispatch, "set_timeline_range", {"start": 10, "end": 500})
    assert result.content.startswith("ok:")
    assert ui_actions[-1]["start"] == 10 and ui_actions[-1]["end"] == 500


def test_tool_descriptions_mention_timeline_units():
    by_name = {s.name: s for s in agentic_qa._TOOL_SPECS}
    assert "timeline_mode" in by_name["get_ui_capabilities"].description
    assert "timeline_mode" in by_name["set_timeline_range"].description
    assert "autoplay_supported" in by_name["play_timeline"].description
    assert "numeric" in by_name["play_timeline"].description

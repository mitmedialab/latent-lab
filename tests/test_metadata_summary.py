"""Summary / single-field views of the metadata document (pure helpers in
app_server/metadata_summary.py, used by the SQLite / v2 / fallback paths;
the PostgreSQL path builds the same shapes in SQL — see
test_data_stream_endpoint.py)."""

import os
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if os.path.join(REPO, "app_server") not in sys.path:
    sys.path.insert(0, os.path.join(REPO, "app_server"))

from metadata_summary import (  # noqa: E402
    MAX_UNIQUE_VALUES,
    cap_unique_values,
    SAMPLE_SIZE,
    metadata_view_mode,
    pick_field,
    summarize_field,
    summarize_fields,
)


def _numeric(name, nums):
    return {
        "name": name, "type": "VARCHAR", "is_numeric": True, "is_categorical": False,
        "values": [{"object_id": i + 1, "value": v} for i, v in enumerate(nums)],
    }


def _categorical(name, strs):
    return {
        "name": name, "type": "VARCHAR", "is_numeric": False, "is_categorical": True,
        "values": [{"object_id": i + 1, "value": v} for i, v in enumerate(strs)],
        "unique_values": sorted(set(strs)),
    }


def test_numeric_summary_has_stats_sample_and_no_values():
    s = summarize_field(_numeric("year", [2001.0, 1999.0, 2010.0]))
    assert s["values"] == [] and s["count"] == 3
    assert s["min"] == 1999.0 and s["max"] == 2010.0 and s["all_integers"] is True
    assert s["sample"] == [2001.0, 1999.0, 2010.0]
    assert s["is_numeric"] is True and s["name"] == "year" and s["type"] == "VARCHAR"
    f = summarize_field(_numeric("score", [0.5, 2.0]))
    assert f["all_integers"] is False


def test_sample_is_capped():
    s = summarize_field(_numeric("n", [float(i) for i in range(SAMPLE_SIZE + 50)]))
    assert len(s["sample"]) == SAMPLE_SIZE and s["count"] == SAMPLE_SIZE + 50
    c = summarize_field(_categorical("c", [f"v{i}" for i in range(SAMPLE_SIZE + 5)]))
    assert len(c["sample"]) == SAMPLE_SIZE and c["count"] == SAMPLE_SIZE + 5


def test_categorical_summary_keeps_unique_values():
    s = summarize_field(_categorical("label", ["b", "a", "b"]))
    assert s["values"] == [] and s["count"] == 3
    assert s["unique_values"] == ["a", "b"] and s["sample"] == ["b", "a", "b"]
    assert "min" not in s


def test_empty_field_summary():
    s = summarize_field({"name": "e", "type": "VARCHAR", "values": [],
                         "is_numeric": False, "is_categorical": False})
    assert s == {"name": "e", "type": "VARCHAR", "values": [], "count": 0,
                 "is_numeric": False, "is_categorical": False}


def test_pick_and_modes():
    fields = [_numeric("a", [1.0]), _categorical("b", ["x"])]
    # The picked entry is the full field plus the categorical unique_count.
    assert pick_field(fields, "b") == [{**fields[1], "unique_count": 1}]
    assert pick_field(fields, "zzz") == []
    assert [f["name"] for f in summarize_fields(fields)] == ["a", "b"]
    assert metadata_view_mode(None, None) == "full"
    assert metadata_view_mode("summary", None) == "summary"
    assert metadata_view_mode("summary", "a") == "field"
    assert metadata_view_mode("bogus", None) == "full"


def test_unique_values_are_capped_with_true_count():
    n = MAX_UNIQUE_VALUES + 250
    field = {
        "name": "patent_id",
        "is_numeric": False,
        "is_categorical": True,
        "unique_values": [f"US{i:07d}" for i in range(n)][::-1],  # unsorted on purpose
        "values": [{"object_id": i, "value": f"US{i:07d}"} for i in range(n)],
    }
    s = summarize_field(field)
    assert s["unique_count"] == n
    assert s["unique_values_truncated"] is True
    assert len(s["unique_values"]) == MAX_UNIQUE_VALUES
    assert s["unique_values"] == sorted(s["unique_values"])
    assert s["unique_values"][0] == "US0000000"
    # The single-field view is capped the same way; the caller's dict is untouched.
    [picked] = pick_field([field], "patent_id")
    assert picked["unique_count"] == n and len(picked["unique_values"]) == MAX_UNIQUE_VALUES
    assert len(field["unique_values"]) == n
    # Under the cap: count present, no truncation flag, list sorted.
    small = cap_unique_values({"is_categorical": True, "unique_values": ["b", "a"]})
    assert small == {"is_categorical": True, "unique_values": ["a", "b"], "unique_count": 2}
    # Non-categorical fields pass through.
    assert cap_unique_values({"is_numeric": True}) == {"is_numeric": True}

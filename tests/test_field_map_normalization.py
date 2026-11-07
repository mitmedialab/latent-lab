"""``normalize_field_map`` (app_server/utils/field_utils.py): the sheet door
accepts a field map in the ``/infer_columns`` vocabulary as well as the
processor one. Pinned here without the app (the door tests in
``test_default_engine_doors.py`` cover the wiring).
"""

from __future__ import annotations

import importlib.util
import os

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_spec = importlib.util.spec_from_file_location(
    "field_utils_under_test", os.path.join(REPO, "app_server", "utils", "field_utils.py")
)
field_utils = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(field_utils)
normalize_field_map = field_utils.normalize_field_map


def test_concept_keys_are_renamed_to_the_processor_fields():
    out, changes = normalize_field_map({
        "embedding": "body", "title": "name", "color_assignment": "kind",
        "image_url": "img", "link_url": "url", "date": "when",
    })
    assert out == {
        "text": "body", "title": "name", "group": "kind", "image": "img", "link": "url", "date": "when",
    }
    assert ("renamed", "image_url", "image") in changes
    assert ("renamed", "link_url", "link") in changes
    assert ("renamed", "embedding", "text") in changes
    assert ("renamed", "color_assignment", "group") in changes


def test_null_and_blank_answers_are_dropped_not_pinned():
    out, changes = normalize_field_map({"title": "t", "text": "x", "image": None, "link": "", "date": "  "})
    assert out == {"title": "t", "text": "x"}
    assert {c[1] for c in changes if c[0] == "dropped"} == {"image", "link", "date"}


def test_an_explicit_canonical_mapping_wins_over_the_concept_key():
    out, changes = normalize_field_map({"image": "poster", "image_url": "img", "text": "x"})
    assert out == {"image": "poster", "text": "x"}
    assert ("ignored", "image_url", "image") in changes


def test_processor_vocabulary_passes_through_unchanged():
    given = {"title": "title", "text": "text", "extra": "extra", "group": "g"}
    out, changes = normalize_field_map(given)
    assert out == given and out is not given and changes == []


def test_empty_and_none_inputs():
    assert normalize_field_map({}) == ({}, [])
    assert normalize_field_map(None) == ({}, [])

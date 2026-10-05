"""Tests for YAML-frontmatter article dating (ADR-064).

Exercises the pure parsing/normalization helpers in
``processing_server.utils.frontmatter``. These are stdlib-only at import
time (``dateutil`` is imported lazily inside ``frontmatter_date_string``),
so they load without the heavy optional deps that ``utils.data`` pulls in —
the conftest stub for ``processing_server.utils.data`` doesn't get in the
way here.
"""

from __future__ import annotations

import pytest

from processing_server.utils.frontmatter import (
    AUTO_DATE_KEYS,
    extract_frontmatter_block,
    extract_frontmatter_value,
    frontmatter_date_string,
    frontmatter_scalars,
    resolve_date_keys,
)


# A trimmed copy of the real newsletter frontmatter shape.
SAMPLE = """---
source_pdf: 19750921.pdf
issue_date: September 21, 1975
volume_number: Vol. I., No. 1
article_title: First Issue Introduction
source_pages: 1
---
# First Issue Introduction

This is the first issue of a series of weekly newsletters.
"""


# ---------------------------------------------------------------------------
# extract_frontmatter_block
# ---------------------------------------------------------------------------

def test_block_extracted():
    block = extract_frontmatter_block(SAMPLE)
    assert block is not None
    assert "issue_date: September 21, 1975" in block
    # Body must not leak into the block.
    assert "First issue of a series" not in block


def test_no_fence_returns_none():
    assert extract_frontmatter_block("# Just a heading\n\nbody") is None


def test_unclosed_block_returns_none():
    # Opening fence but no closing one — don't swallow the whole document.
    assert extract_frontmatter_block("---\nissue_date: 1975\nno closing fence") is None


def test_leading_hr_is_not_frontmatter():
    # A `---` that isn't on line 1 must not be treated as an opening fence.
    text = "Intro paragraph.\n\n---\n\nMore text.\n"
    assert extract_frontmatter_block(text) is None


def test_dotdotdot_closing_fence():
    text = "---\ndate: 2020-01-02\n...\nbody\n"
    block = extract_frontmatter_block(text)
    assert block == "date: 2020-01-02"


def test_bom_tolerated():
    block = extract_frontmatter_block("﻿" + SAMPLE)
    assert block is not None and "issue_date" in block


def test_crlf_endings():
    text = "---\r\nissue_date: March 3, 1976\r\n---\r\nbody\r\n"
    assert frontmatter_scalars(text).get("issue_date") == "March 3, 1976"


# ---------------------------------------------------------------------------
# frontmatter_scalars
# ---------------------------------------------------------------------------

def test_scalars_parsed():
    s = frontmatter_scalars(SAMPLE)
    assert s["issue_date"] == "September 21, 1975"
    assert s["article_title"] == "First Issue Introduction"
    assert s["source_pages"] == "1"


def test_quotes_stripped():
    s = frontmatter_scalars('---\ndate: "1975-09-21"\ntitle: \'Hi\'\n---\n')
    assert s["date"] == "1975-09-21"
    assert s["title"] == "Hi"


def test_nested_and_list_lines_skipped():
    text = (
        "---\n"
        "date: 1999-12-31\n"
        "author:\n"
        "  name: Lee\n"
        "tags:\n"
        "  - news\n"
        "  - lisp\n"
        "---\n"
    )
    s = frontmatter_scalars(text)
    # Top-level keys are kept (mapping/sequence parents carry an empty
    # scalar value); their nested children are not.
    assert s == {"date": "1999-12-31", "author": "", "tags": ""}
    assert "name" not in s
    assert "news" not in s


def test_comment_lines_skipped():
    s = frontmatter_scalars("---\n# a comment\ndate: 2001-01-01\n---\n")
    assert s == {"date": "2001-01-01"}


def test_no_frontmatter_gives_empty_dict():
    assert frontmatter_scalars("plain body, no fence") == {}


# ---------------------------------------------------------------------------
# extract_frontmatter_value
# ---------------------------------------------------------------------------

def test_value_first_present_key_wins():
    # `date` absent, so it should fall through to `issue_date`.
    assert extract_frontmatter_value(SAMPLE, ["date", "issue_date"]) == "September 21, 1975"


def test_value_case_insensitive_key():
    assert extract_frontmatter_value(SAMPLE, ["ISSUE_DATE"]) == "September 21, 1975"


def test_value_missing_returns_none():
    assert extract_frontmatter_value(SAMPLE, ["nonexistent"]) is None


def test_value_empty_keys_returns_none():
    assert extract_frontmatter_value(SAMPLE, []) is None


def test_empty_value_skipped_for_next_key():
    text = "---\ndate:\nissue_date: 1975-09-21\n---\n"
    assert extract_frontmatter_value(text, ["date", "issue_date"]) == "1975-09-21"


# ---------------------------------------------------------------------------
# resolve_date_keys
# ---------------------------------------------------------------------------

def test_resolve_none_and_empty_defaults_to_auto():
    # ADR-064: dating is ON by default — unset/blank means auto.
    assert resolve_date_keys(None) == AUTO_DATE_KEYS
    assert resolve_date_keys("") == AUTO_DATE_KEYS
    assert resolve_date_keys("   ") == AUTO_DATE_KEYS
    assert resolve_date_keys(123) == AUTO_DATE_KEYS  # type: ignore[arg-type]


def test_resolve_disable_tokens():
    for tok in ["off", "none", "None", "OFF", "false", "no", "mtime", "disabled"]:
        assert resolve_date_keys(tok) == [], tok


def test_resolve_auto():
    assert resolve_date_keys("auto") == AUTO_DATE_KEYS
    assert resolve_date_keys("AUTO") == AUTO_DATE_KEYS
    # Returns a copy, not the shared list.
    got = resolve_date_keys("auto")
    got.append("mutated")
    assert "mutated" not in AUTO_DATE_KEYS


def test_resolve_single_key():
    assert resolve_date_keys("issue_date") == ["issue_date"]


def test_resolve_comma_and_whitespace_list():
    assert resolve_date_keys("date, issue_date") == ["date", "issue_date"]
    assert resolve_date_keys("date   issue_date") == ["date", "issue_date"]


# ---------------------------------------------------------------------------
# frontmatter_date_string (end-to-end normalization)
# ---------------------------------------------------------------------------

def test_date_string_normalizes_long_form():
    iso = frontmatter_date_string(SAMPLE, resolve_date_keys("issue_date"))
    assert iso == "1975-09-21T00:00:00"


def test_date_string_auto_finds_issue_date():
    # `auto` tries `date` (absent) then `issue_date` (present).
    iso = frontmatter_date_string(SAMPLE, resolve_date_keys("auto"))
    assert iso == "1975-09-21T00:00:00"


def test_date_string_iso_input_roundtrips():
    text = "---\ndate: 2015-06-01T09:30:00\n---\n"
    assert frontmatter_date_string(text, ["date"]) == "2015-06-01T09:30:00"


def test_date_string_unparseable_returns_none():
    text = "---\nissue_date: not a date at all\n---\n"
    assert frontmatter_date_string(text, ["issue_date"]) is None


def test_date_string_missing_key_returns_none():
    assert frontmatter_date_string(SAMPLE, ["nope"]) is None


def test_date_string_output_roundtrips_through_fromisoformat():
    from datetime import datetime

    iso = frontmatter_date_string(SAMPLE, ["issue_date"])
    # The folder pipeline parses folder dates with datetime.fromisoformat;
    # our normalized output must survive that.
    assert datetime.fromisoformat(iso) == datetime(1975, 9, 21)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-v"]))

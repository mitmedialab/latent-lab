"""``shared/parser_status.py`` — the launcher-reported state of the OCR
parser service, and the two places that consult it before treating the
parser as available (the v2 file lane's ``parser_enabled`` and the paired
vision lane's ``paired_vision_backend``).

``OCR_PARSING=true`` only says a parser is meant to run. The desktop app
records whether it actually came up in the file ``OCR_PARSER_STATUS_FILE``
names; a ``failed`` / ``unavailable`` state must read as "off".
"""

import json
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "processing_server")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from shared import parser_status  # noqa: E402


@pytest.fixture
def status_file(tmp_path, monkeypatch):
    # A directory with a space, like "~/Library/Application Support".
    folder = tmp_path / "Application Support"
    folder.mkdir()
    path = folder / "parser-status.json"
    monkeypatch.setenv(parser_status.STATUS_FILE_ENV, str(path))
    parser_status.reset_cache()

    def write(payload):
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
        parser_status.reset_cache()

    yield write
    parser_status.reset_cache()


def test_no_supervisor_means_no_opinion(monkeypatch):
    monkeypatch.delenv(parser_status.STATUS_FILE_ENV, raising=False)
    parser_status.reset_cache()
    assert parser_status.parser_down_reason() is None


def test_missing_or_broken_file_is_not_evidence_of_a_dead_parser(status_file):
    assert parser_status.parser_down_reason() is None  # no file yet
    status_file("{not json")
    assert parser_status.parser_down_reason() is None
    status_file("[1, 2]")
    assert parser_status.parser_down_reason() is None


@pytest.mark.parametrize("state", ["starting", "ready", "", "something-new"])
def test_starting_and_ready_are_not_down(status_file, state):
    status_file({"state": state, "phase": "downloading"})
    assert parser_status.parser_down_reason() is None


@pytest.mark.parametrize("state", ["failed", "unavailable", "FAILED"])
def test_failed_and_unavailable_are_down(status_file, state):
    status_file({"state": state})
    assert state.lower() in parser_status.parser_down_reason()


def test_reason_is_the_first_line_of_the_detail(status_file):
    status_file({
        "state": "failed",
        "detail": "OCR parser exited with code 1 before becoming healthy. Last output:\nline 122: No such file",
    })
    assert parser_status.parser_down_reason() == (
        "OCR parser exited with code 1 before becoming healthy. Last output:"
    )


def test_recovery_is_seen_after_the_cache_ttl(status_file, monkeypatch):
    status_file({"state": "failed"})
    assert parser_status.parser_down_reason()
    status_file({"state": "ready"})  # reset_cache() stands in for the TTL
    assert parser_status.parser_down_reason() is None


def test_paired_vision_backend_is_off_while_the_parser_is_down(status_file, monkeypatch):
    media = pytest.importorskip("shared.ingest.media")
    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    status_file({"state": "starting"})
    assert media.paired_vision_backend() == "parser"
    status_file({"state": "failed", "detail": "died"})
    assert media.paired_vision_backend() is None
    assert media.paired_text_task_for("nomic-embed-text") is None
    status_file({"state": "ready"})
    assert media.paired_vision_backend() == "parser"


def test_v2_file_lane_sees_a_dead_parser_as_disabled(status_file, monkeypatch):
    document_parse = pytest.importorskip("utils.document_parse")
    monkeypatch.setenv("OCR_PARSING", "true")
    status_file({"state": "ready"})
    assert document_parse.parser_enabled() is True
    status_file({"state": "unavailable", "detail": "No Python interpreter is available."})
    assert document_parse.parser_enabled() is False
    text, parser_id, reason = document_parse.parse_raw_file("file:///nowhere/scan.pdf", "application/pdf", "scan.pdf")
    assert text is None and parser_id is None
    assert "not running" in reason and "No Python interpreter" in reason
    monkeypatch.setenv("OCR_PARSING", "false")
    status_file({"state": "ready"})
    assert document_parse.parser_enabled() is False

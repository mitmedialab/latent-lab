"""Which files the processing server sends to the OCR parser service
(``processing_server.utils.parser_routing``).

A 1,783-file Markdown corpus sat in step 2 for days because every ``.md``
went to the parser service as its own serialised round trip, for a handler
that only reads the file back as text. These tests pin the routing that
keeps text files on the processing server, and that nothing else moved.
"""

from __future__ import annotations

import pytest

from processing_server.utils.parser_routing import (
    ALL_PARSER_SUPPORTED_TYPES,
    PARSER_DOCUMENT_TYPES,
    PARSER_IMAGE_TYPES,
    PARSER_SPREADSHEET_TYPES,
    PARSER_TEXT_TYPES,
    SKIP_TEXT,
    SKIP_UNSUPPORTED,
    SKIP_VISION_EMBED,
    is_parser_supported_type,
    parser_skip_reason,
)
from shared.utils.file_types import EXTENSION_TO_MIME

DEFAULTS = dict(parser_embeds=False, vision_embeds=False, text_files=False)


def test_supported_set_is_the_union_of_the_four_categories():
    assert ALL_PARSER_SUPPORTED_TYPES == (
        PARSER_TEXT_TYPES | PARSER_SPREADSHEET_TYPES | PARSER_DOCUMENT_TYPES | PARSER_IMAGE_TYPES
    )
    assert is_parser_supported_type("application/pdf")
    assert not is_parser_supported_type("application/rtf")
    assert not is_parser_supported_type(None)
    assert not is_parser_supported_type("")


@pytest.mark.parametrize("ext", [".md", ".mdx", ".txt", ".py", ".json", ".html", ".yaml"])
def test_text_and_code_files_are_read_directly_by_default(ext):
    mime = EXTENSION_TO_MIME[ext]
    assert mime in PARSER_TEXT_TYPES, f"{ext} → {mime} must be a parser text type"
    assert parser_skip_reason(mime, **DEFAULTS) == SKIP_TEXT


@pytest.mark.parametrize(
    "mime",
    sorted(PARSER_DOCUMENT_TYPES | PARSER_SPREADSHEET_TYPES),
)
def test_documents_and_spreadsheets_always_go_to_the_parser(mime):
    assert parser_skip_reason(mime, **DEFAULTS) is None
    assert parser_skip_reason(mime, parser_embeds=True, vision_embeds=True, text_files=True) is None


def test_images_go_to_the_parser_unless_vision_embedded_directly():
    assert parser_skip_reason("image/png", **DEFAULTS) is None
    assert parser_skip_reason("image/png", **{**DEFAULTS, "vision_embeds": True}) == SKIP_VISION_EMBED
    # Vision embedding never affects text routing and vice versa.
    assert parser_skip_reason("text/markdown", **{**DEFAULTS, "vision_embeds": True}) == SKIP_TEXT
    assert parser_skip_reason("image/png", **{**DEFAULTS, "text_files": True}) is None


def test_parser_side_embeddings_need_the_text_on_the_parser():
    assert parser_skip_reason("text/markdown", **{**DEFAULTS, "parser_embeds": True}) is None
    assert parser_skip_reason("text/plain", **{**DEFAULTS, "parser_embeds": True}) is None


def test_operator_can_restore_the_old_text_routing():
    assert parser_skip_reason("text/markdown", **{**DEFAULTS, "text_files": True}) is None


@pytest.mark.parametrize("mime", [None, "", "application/rtf", "video/mp4"])
def test_unsupported_types_are_reported_as_such(mime):
    assert parser_skip_reason(mime, **DEFAULTS) == SKIP_UNSUPPORTED


def test_module_flags_follow_the_environment(monkeypatch):
    import importlib

    import processing_server.utils.parser_routing as routing

    monkeypatch.setenv("PARSER_TEXT_FILES", "true")
    monkeypatch.setenv("PARSER_EMBEDS", "false")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "false")
    try:
        reloaded = importlib.reload(routing)
        assert reloaded.PARSER_TEXT_FILES is True
        # No overrides → the module-level flags decide.
        assert reloaded.parser_skip_reason("text/markdown") is None
        monkeypatch.setenv("PARSER_TEXT_FILES", "FALSE ")
        reloaded = importlib.reload(routing)
        assert reloaded.PARSER_TEXT_FILES is False
        assert reloaded.parser_skip_reason("text/markdown") == reloaded.SKIP_TEXT
    finally:
        monkeypatch.delenv("PARSER_TEXT_FILES", raising=False)
        importlib.reload(routing)

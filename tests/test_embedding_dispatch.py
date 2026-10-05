"""Static checks that the embedding pipeline's dispatch logic is intact.

``process_embeddings_requests`` picks *which* batch processor handles a
requests file based on the current embedding provider's capabilities. A
regression here would silently break whole code paths (e.g. Ollama
parser-vision falling through to the bulk processor), so we assert the
dispatch shape directly from the source.
"""

from __future__ import annotations

import inspect

from processing_server.utils import embeddings as emb_mod


def test_multimodal_batcher_accepts_new_and_legacy_tags():
    """Must recognise both ``"multimodal"`` and legacy ``"gemini_multimodal"``."""
    src = inspect.getsource(emb_mod._process_multimodal_batch)
    # The tuple literal in the source is one of these two spellings.
    assert (
        '("multimodal", "gemini_multimodal")' in src
        or "'multimodal', 'gemini_multimodal'" in src
    ), "multimodal batcher should accept both the new and legacy embedding_type tags"


def test_ollama_batcher_still_handles_parser_vision():
    """The Ollama-specific path still knows how to split parser_vision requests."""
    src = inspect.getsource(emb_mod._process_embeddings_batch)
    assert '"text"' in src
    assert '"parser_vision"' in src


def test_main_dispatcher_routes_by_capability_and_keeps_ollama_branch():
    src = inspect.getsource(emb_mod.process_embeddings_requests)
    assert "supports_multimodal_embedding" in src, (
        "main dispatcher must fire the multimodal path based on capability, "
        "not a hard-coded provider name"
    )
    assert 'get_embedding_provider() == "ollama"' in src, (
        "Ollama batching branch must still be reachable"
    )


def test_read_path_recognises_all_vision_tags():
    """``create_object_identifier_to_embedding`` must parse every vision tag we emit."""
    src = inspect.getsource(emb_mod.create_object_identifier_to_embedding)
    for tag in ("image", "parser_vision", "multimodal", "gemini_multimodal"):
        assert f'"{tag}"' in src or f"'{tag}'" in src, (
            f"read-path should recognise embedding_type {tag!r}"
        )


def test_gemini_alias_preserved():
    """Legacy callers importing ``_process_gemini_batch`` keep working."""
    assert emb_mod._process_gemini_batch is emb_mod._process_multimodal_batch


def test_extract_and_process_parser_vision_still_exists():
    """Fallback path used for OpenAI + parser_vision must still be wired in."""
    assert hasattr(emb_mod, "_extract_and_process_parser_vision")
    src = inspect.getsource(emb_mod._extract_and_process_parser_vision)
    assert '"parser_vision"' in src

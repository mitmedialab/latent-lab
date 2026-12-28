"""Tests for ``processing_server.live_sources.push_adapter``.

Exercises the PushSourceAdapter end-to-end against a payload shaped
like a partner's batches (Reddit-style items with Cohere
``embed-v4.0`` embeddings):

- field mapping: dedupKey → id, sourceData.title → title, media[].thumbnailUrl → image,
  authorMetadata.subredditPrefixed → metadata.group, etc.
- soft-delete via field-wise merge (later batches overlay earlier)
- ``fetch_changes`` coalesces pending batches and atomically moves them to processed/
- batch idempotency by id
- HMAC signature helper

No DB, no network — the DB lookup inside ``fetch_changes`` is wrapped
in a try/except, so if SQLAlchemy isn't available the adapter falls
back to "treat all items as new". We assert against the deletion path,
which doesn't depend on DB state.

See ADR-053.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import sys
import types

import pytest


# ---------------------------------------------------------------------------
# Module loaders
# ---------------------------------------------------------------------------


def _load_live_sources():
    if "shared.live_sources" in sys.modules:
        return sys.modules["shared.live_sources"]
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.live_sources")
    sys.modules["shared.utils.logging"] = log_stub
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    spec = importlib.util.spec_from_file_location(
        "shared.live_sources", os.path.join(repo_root, "shared", "live_sources.py")
    )
    m = importlib.util.module_from_spec(spec)
    sys.modules["shared.live_sources"] = m
    spec.loader.exec_module(m)
    return m


def _load_push_adapter():
    if "push_adapter_test" in sys.modules:
        return sys.modules["push_adapter_test"]
    _load_live_sources()  # make sure shared.live_sources is loaded first
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    spec = importlib.util.spec_from_file_location(
        "push_adapter_test",
        os.path.join(
            repo_root, "processing_server", "live_sources", "push_adapter.py"
        ),
    )
    m = importlib.util.module_from_spec(spec)
    sys.modules["push_adapter_test"] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def adapters(tmp_path, monkeypatch):
    """Yield (live_sources_module, push_adapter_module) with a temp root."""
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    ls = _load_live_sources()
    oa = _load_push_adapter()
    return ls, oa


# ---------------------------------------------------------------------------
# Sample payload (invented values in the partner payload's JSON shape)
# ---------------------------------------------------------------------------


def _sample_items():
    return [
        {
            "_id": "convex_id_a",
            "dedupKey": "reddit:t3_aaaa",
            "text": "Every lighthouse on this coast was rebuilt ...",
            "url": "https://www.reddit.com/r/example/comments/aaaa/",
            "createdAt": 1777176480570,
            "embedding": [0.1, 0.2, 0.3, 0.4],
            "embeddingModel": "embed-v4.0",
            "embeddingDimensions": 4,
            "activeCollected": True,
            "media": [
                {
                    "type": "image",
                    "thumbnailUrl": "https://example.com/a.jpg",
                    "url": "https://example.com/a.jpg",
                }
            ],
            "sourceData": {"title": "Storm lanterns"},
            "authorMetadata": {"subredditPrefixed": "r/example"},
            "source": "reddit",
            "engagementLikes": 612,
            "engagementReplies": 52,
            "platformId": "t3_aaaa",
        },
        {
            "_id": "convex_id_b",
            "dedupKey": "reddit:t3_bbbb",
            "text": "Would you sail it?",
            "url": "https://www.reddit.com/r/example2/comments/bbbb/",
            "createdAt": 1777563050387,
            "embedding": [0.5, 0.6, 0.7, 0.8],
            "embeddingModel": "embed-v4.0",
            "embeddingDimensions": 4,
            "activeCollected": True,
            "sourceData": {"title": "sail?"},
            "source": "reddit",
        },
    ]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_ingest_then_materialize_round_trip(adapters):
    ls, oa = adapters
    ls.ingest_push_batch("push", 100, {"items": _sample_items()})

    adapter = oa.PushSourceAdapter(100)
    items = asyncio.run(adapter.materialize_items(["reddit:t3_aaaa", "reddit:t3_bbbb"]))
    assert len(items) == 2
    by_id = {it.id: it for it in items}

    a = by_id["reddit:t3_aaaa"]
    assert a.title == "Storm lanterns"
    assert a.text.startswith("Every lighthouse")
    assert a.image == "https://example.com/a.jpg"
    assert a.embedding == [0.1, 0.2, 0.3, 0.4]
    assert a.metadata["group"] == "r/example"
    assert a.metadata["embeddingModel"] == "embed-v4.0"
    assert a.metadata["embeddingDimensions"] == 4
    assert a.deleted is False


def test_soft_delete_overlays_existing_data_via_merge(adapters):
    """A {dedupKey, activeCollected: false} batch must NOT clobber the
    full record from a prior batch; merge applies field-wise."""
    ls, oa = adapters
    ls.ingest_push_batch("push", 101, {"items": _sample_items()})
    ls.soft_delete_push_items("push", 101, ["reddit:t3_aaaa"])

    adapter = oa.PushSourceAdapter(101)
    items = asyncio.run(adapter.materialize_items(["reddit:t3_aaaa"]))
    assert len(items) == 1
    item = items[0]
    # Title + text + embedding from the original batch survive.
    assert item.title == "Storm lanterns"
    assert item.embedding == [0.1, 0.2, 0.3, 0.4]
    # But the deletion bit overlays.
    assert item.deleted is True


def test_fetch_changes_coalesces_pending_and_classifies_deletions(adapters):
    ls, oa = adapters
    ls.ingest_push_batch("push", 102, {"items": _sample_items()})
    ls.soft_delete_push_items("push", 102, ["reddit:t3_aaaa"])

    adapter = oa.PushSourceAdapter(102)
    cs = asyncio.run(adapter.fetch_changes(None))

    # The deletion-flagged item lands in deleted_files, the other in new_files
    # (no DB rows ⇒ adapter falls back to "all unknown items are new").
    assert "reddit:t3_aaaa" in cs.deleted_files
    assert "reddit:t3_bbbb" in cs.new_files
    assert cs.sync_token  # latest batch_id wins

    # Pending dir is now empty; processed/ has both batches.
    pending = os.path.join(str(adapter.pending_dir))
    processed = os.path.join(str(adapter.processed_dir))
    assert [f for f in os.listdir(pending) if f.endswith(".jsonl")] == []
    assert len([f for f in os.listdir(processed) if f.endswith(".jsonl")]) == 2


def test_batch_ids_follow_arrival_even_when_the_clock_stands_still(adapters, monkeypatch):
    """Two batches minted in the same millisecond (and the same coarse
    mtime tick — Linux stamps files from a 1–10 ms clock) must still merge
    in arrival order, or a retraction can be overlaid by the record it
    retracts. The writer bumps each id past the newest batch on disk, so
    the filename alone orders them; freeze the clock to force the tie."""
    ls, oa = adapters
    monkeypatch.setattr("time.time", lambda: 1_700_000_000.0)

    first = ls.ingest_push_batch("push", 107, {"items": _sample_items()})
    second = ls.soft_delete_push_items("push", 107, ["reddit:t3_aaaa"])
    third = ls.ingest_push_batch("push", 107, {"items": [{"dedupKey": "reddit:t3_cccc"}]})
    millis = [int(b.split("-")[0]) for b in (first, second, third)]
    assert millis == sorted(millis) and len(set(millis)) == 3, millis
    assert millis[0] == 1_700_000_000_000

    cs = asyncio.run(oa.PushSourceAdapter(107).fetch_changes(None))
    assert "reddit:t3_aaaa" in cs.deleted_files
    assert "reddit:t3_bbbb" in cs.new_files
    assert "reddit:t3_cccc" in cs.new_files
    assert cs.sync_token == third

    # A later batch minted after the archive has moved on still sorts last:
    # the bump reads processed/ too.
    fourth = ls.ingest_push_batch("push", 107, {"items": [{"dedupKey": "reddit:t3_dddd"}]})
    assert int(fourth.split("-")[0]) == millis[-1] + 1


def test_fetch_changes_with_empty_pending_returns_no_op(adapters):
    ls, oa = adapters
    adapter = oa.PushSourceAdapter(103)
    cs = asyncio.run(adapter.fetch_changes("prev-token"))
    assert cs.is_empty()
    # Empty case echoes the caller's last token so the watcher's
    # "no-op" branch fires.
    assert cs.sync_token == "prev-token"


def test_link_for_returns_original_url_from_cached_payload(adapters):
    ls, oa = adapters
    ls.ingest_push_batch("push", 104, {"items": _sample_items()})
    adapter = oa.PushSourceAdapter(104)
    assert adapter.link_for("reddit:t3_aaaa") == (
        "https://www.reddit.com/r/example/comments/aaaa/"
    )
    # Unknown id ⇒ None
    assert adapter.link_for("not-an-id") is None


def test_hmac_signature_helper(adapters):
    _, oa = adapters
    sig = oa.PushSourceAdapter.hmac_signature("hex-key", b"payload")
    assert sig.startswith("sha256=")
    # Same input produces the same signature
    assert sig == oa.PushSourceAdapter.hmac_signature("hex-key", b"payload")
    # Different key changes signature
    assert sig != oa.PushSourceAdapter.hmac_signature("other-key", b"payload")


def test_ingest_dedupe_by_id_within_batch(adapters):
    """Two rows with the same dedupKey collapse to the merged latest."""
    ls, oa = adapters
    items = [
        {"dedupKey": "x:1", "text": "first"},
        {"dedupKey": "x:1", "text": "second"},
    ]
    ls.ingest_push_batch("push", 105, {"items": items})
    adapter = oa.PushSourceAdapter(105)
    materialised = asyncio.run(adapter.materialize_items(["x:1"]))
    assert len(materialised) == 1
    assert materialised[0].text == "second"


def test_only_http_urls_become_item_links(adapters):
    """A partner's ``url`` is a string in a payload: only an http(s) URL
    becomes the item's link (materialisation and ``link_for`` alike); a
    file:// or other scheme is dropped and the row kept."""
    ls, oa = adapters
    items = _sample_items()
    items[0]["url"] = "file:///etc/passwd"
    items[1]["url"] = "javascript:alert(1)"
    items.append({
        "_id": "convex_id_c",
        "dedupKey": "reddit:t3_cccc",
        "text": "A plain post",
        "url": "https://www.reddit.com/r/example3/comments/cccc/",
        "activeCollected": True,
        "sourceData": {"title": "plain"},
        "source": "reddit",
    })
    ls.ingest_push_batch("push", 101, {"items": items})
    adapter = oa.PushSourceAdapter(101)
    materialised = asyncio.run(adapter.materialize_items(["reddit:t3_aaaa", "reddit:t3_bbbb", "reddit:t3_cccc"]))
    by_id = {it.id: it for it in materialised}
    assert set(by_id) == {"reddit:t3_aaaa", "reddit:t3_bbbb", "reddit:t3_cccc"}
    assert by_id["reddit:t3_aaaa"].link is None and by_id["reddit:t3_bbbb"].link is None
    assert by_id["reddit:t3_cccc"].link == "https://www.reddit.com/r/example3/comments/cccc/"
    assert adapter.link_for("reddit:t3_aaaa") is None
    assert adapter.link_for("reddit:t3_cccc") == "https://www.reddit.com/r/example3/comments/cccc/"

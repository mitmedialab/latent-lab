"""shared/storage/content_links.py (ADR-083): the one place that knows how a
folder dataset's stored file is linked — the app-server path the ingest
writes, the legacy URL straight into the bucket that older rows carry, and
the storage key both resolve to — plus the Alembic data migration that
rewrites the legacy rows, pinned to the same rules. Pure; no network, no
database.
"""

import importlib.util
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.storage import content_links as cl  # noqa: E402

REPO = os.path.join(os.path.dirname(__file__), "..")
MIGRATION = os.path.join(REPO, "sql", "migrations", "versions", "c8d9e0f1a2b3_content_links_private_bucket.py")


def _load_migration():
    """The migration module without Alembic (only its pure helper is used)."""
    if "alembic" not in sys.modules:
        alembic = types.ModuleType("alembic")
        alembic.op = None
        sys.modules["alembic"] = alembic
    spec = importlib.util.spec_from_file_location("content_links_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ── the writer ──────────────────────────────────────────────────────────

def test_content_link_is_the_api_path_with_the_name_encoded():
    assert cl.content_link("demo", "report.pdf") == "/dataset/demo/files/report.pdf"
    assert cl.content_link("demo", "a b.pdf") == "/dataset/demo/files/a%20b.pdf"
    assert cl.content_link("demo", "ü – é.txt") == "/dataset/demo/files/%C3%BC%20%E2%80%93%20%C3%A9.txt"
    # a slash in a name would make a second segment; it is encoded away
    assert cl.content_link("demo", "a/b.txt") == "/dataset/demo/files/a%2Fb.txt"
    assert cl.content_storage_key("demo", "a b.pdf") == "data/demo/content/a b.pdf"
    assert cl.content_prefix("demo") == "data/demo/content/"


def test_the_api_path_round_trips_through_the_parser():
    for name in ("report.pdf", "a b.pdf", "ü – é.txt", "x%20y.txt", "100%.csv", "a#b.txt", "q?.txt"):
        assert cl.parse_content_link(cl.content_link("demo", name)) == ("demo", name), name


# ── the parser ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "link,expected",
    [
        ("/dataset/demo/files/a%20b.pdf", ("demo", "a b.pdf")),
        # the client prefixes BASE_URL, with or without a proxy's /api
        ("http://localhost:8000/dataset/demo/files/x.txt", ("demo", "x.txt")),
        ("https://maps.example.org/api/dataset/demo/files/%C3%BC.txt", ("demo", "ü.txt")),
        # legacy: straight into a self-hosted store (any host and port) …
        ("http://object-store:9000/latent-lab-dataset-bucket/data/demo/content/report%20v2.pdf", ("demo", "report v2.pdf")),
        ("http://localhost:9000/bucket/data/demo/content/x.pdf", ("demo", "x.pdf")),
        # … or into GCS
        ("https://storage.googleapis.com/bucket/data/demo/content/x.pdf", ("demo", "x.pdf")),
        # a query or fragment does not change which object is meant
        ("http://h/b/data/demo/content/x.pdf?x=1#frag", ("demo", "x.pdf")),
        ("  /dataset/demo/files/x.txt  ", ("demo", "x.txt")),
    ],
)
def test_parse_content_link_accepts_both_shapes(link, expected):
    assert cl.parse_content_link(link) == expected


@pytest.mark.parametrize(
    "link",
    [
        None, 42, "", "   ",
        "https://example.com/page.html",               # an external link
        "file:///Users/me/doc.pdf",                     # a local file
        "javascript:alert(1)",
        "/bucket/data/demo/content/x.pdf",              # a legacy PATH without its host is nothing we stored
        "data/demo/content/x.pdf",                      # a bare storage key
        "http://h/b/data/demo/content/a/b.txt",         # the content folder is flat
        "http://h/b/data/demo/content/",                # no name
        "http://h/b/data//content/x.pdf",               # no slug
        "/dataset/demo/files/",
        "/dataset/demo/files/..",
        "/dataset/demo/files/%2E%2E",
        "/dataset/demo/files/a%2Fb.txt/c",
        "/dataset/demo/thumbnail/1.png",                # another route
        "/dataset/demo/content/5",                      # the by-object-id route
        "/dataset//files/x.txt",
        "ftp://h/b/data/demo/content/x.pdf",
        "http:///b/data/demo/content/x.pdf",            # no host
    ],
)
def test_parse_content_link_refuses_everything_else(link):
    assert cl.parse_content_link(link) is None


def test_names_with_a_path_separator_or_control_character_are_refused():
    assert cl.parse_content_link("/dataset/demo/files/a%2Fb.txt") is None
    assert cl.parse_content_link("/dataset/demo/files/a%5Cb.txt") is None
    assert cl.parse_content_link("/dataset/demo/files/a%00b.txt") is None
    assert cl.parse_content_link("/dataset/demo/files/a%0Ab.txt") is None


# ── the normaliser (what a browser gets) ────────────────────────────────

def test_normalize_object_link_rewrites_only_legacy_bucket_urls():
    assert cl.normalize_object_link(
        "http://object-store:9000/bucket/data/demo/content/report%20v2.pdf"
    ) == "/dataset/demo/files/report%20v2.pdf"
    assert cl.normalize_object_link(
        "https://storage.googleapis.com/bucket/data/demo/content/x.pdf"
    ) == "/dataset/demo/files/x.pdf"
    for untouched in (
        "/dataset/demo/files/x.pdf",
        "https://example.com/a.pdf",
        "https://github.com/o/r/blob/main/README.md#L1-L9",
        "file:///Users/me/doc.pdf",
        "javascript:alert(1)",
        "",
        None,
    ):
        assert cl.normalize_object_link(untouched) == untouched


def test_is_legacy_store_link():
    assert cl.is_legacy_store_link("http://h:9000/b/data/demo/content/x.pdf")
    assert cl.is_legacy_store_link("https://storage.googleapis.com/b/data/demo/content/x.pdf")
    assert not cl.is_legacy_store_link("/dataset/demo/files/x.pdf")
    assert not cl.is_legacy_store_link("https://example.com/data/demo/content/x.pdf/extra")
    assert not cl.is_legacy_store_link("http://h/b/data/demo/content/a/b.txt")
    assert not cl.is_legacy_store_link(None)


# ── the data migration follows the same rules ───────────────────────────

@pytest.mark.parametrize(
    "link,slug",
    [
        ("http://object-store:9000/bucket/data/demo/content/report%20v2.pdf", "demo"),
        ("https://storage.googleapis.com/b/data/demo/content/%C3%BC%20%26%20x.txt", "demo"),
        ("http://localhost:9000/b/data/demo/content/x.txt?x=1", "demo"),
        ("http://h/b/data/demo/content/100%25.csv", "demo"),
    ],
)
def test_migration_rewrites_a_legacy_link_exactly_as_the_shared_helper(link, slug):
    migration = _load_migration()
    assert migration.rewrite_legacy_link(link, slug) == cl.normalize_object_link(link)
    assert cl.parse_content_link(migration.rewrite_legacy_link(link, slug)) == cl.parse_content_link(link)


@pytest.mark.parametrize(
    "link,slug",
    [
        ("http://localhost:9000/b/data/other/content/x.txt", "demo"),   # another dataset's prefix
        ("https://example.com/a.pdf", "demo"),                          # an external link
        ("/dataset/demo/files/x.txt", "demo"),                           # already the API path
        ("file:///Users/me/x.txt", "demo"),
        ("http://h/b/data/demo/content/a/b.txt", "demo"),               # nested name
        ("http://h/b/data/demo/content/", "demo"),
        (None, "demo"),
    ],
)
def test_migration_leaves_every_other_link_alone(link, slug):
    migration = _load_migration()
    assert migration.rewrite_legacy_link(link, slug) is None


def test_migration_and_shared_module_carry_the_same_legacy_pattern():
    migration = _load_migration()
    assert migration.LEGACY_PATH_RE.pattern == cl._LEGACY_PATH_RE.pattern

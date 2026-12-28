"""Algorithmic Mirror upload door — the social-media export parsers and
``POST /merge_social_media_files_to_sparse_csv`` end to end against the
REAL app_server/main.py, backed by in-memory SQLite with object storage
stubbed (the test_convergence_endpoint.py harness).

Why this suite exists: on the Mirror deployment this endpoint IS the
product — the landing links straight to /upload and every visitor's first
action is this POST with their YouTube / TikTok / Netflix exports. A
regression here surfaces to them as a bare "Something went wrong" toast.
The fixtures under tests/fixtures/mirror_exports/ are synthetic files in
the exact shapes the platforms ship (see the README there) — every value in
them is invented, none is derived from a real export — including the
awkward cases: Netflix's UTF-8 BOM, Takeout's locale-specific "Watched"
verb, ad impressions, removed videos, non-English date formats.

CI runs this file on its own in .github/workflows/mirror-upload.yml with
LATENTLAB_REQUIRE_MIRROR_TESTS=1, which turns the dependency skips below
into hard failures — a missing package must fail that job, not quietly
skip the one test the deployment depends on. Elsewhere (the generic
pytest job, a minimal local env) the suite skips when fastapi is absent.
"""
from __future__ import annotations

import glob
import importlib
import io
import json
import os
import sys
import types

import pytest

_REQUIRE = os.getenv("LATENTLAB_REQUIRE_MIRROR_TESTS") == "1"


def _need(module: str):
    """Import a dependency, skipping the suite when it's absent — unless the
    dedicated CI job asked for a hard failure instead."""
    if _REQUIRE:
        return importlib.import_module(module)
    return pytest.importorskip(module)


_need("fastapi")
_need("multipart")  # python-multipart: FastAPI's multipart form parsing
_need("sqlalchemy")
_need("bs4")
_need("pgvector")  # shared.database.v2 is imported via serving_v2

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

FIXTURES = os.path.join(REPO, "tests", "fixtures", "mirror_exports")
ENDPOINT = "/merge_social_media_files_to_sparse_csv"
CSV_HEADER = "title,text,date,group,image,link"


# --- Heavy-native-lib stubs (verbatim pattern of test_app_server_auth.py) ---

class _Anything:
    def __init__(self, *a, **k):
        pass

    def __call__(self, *a, **k):
        return _Anything()

    def __getattr__(self, item):
        return _Anything()


def _permissive_module(name):
    mod = types.ModuleType(name)
    mod.__getattr__ = lambda item: _Anything()  # PEP 562
    return mod


_STUB_NAMES = [
    "torch",
    "torch.nn",
    "torch.nn.functional",
    "transformers",
    "PIL",
    "PIL.Image",
    "playwright",
    "playwright.async_api",
    "lap",
    "notion_client",
]


def _install_stubs():
    for name in _STUB_NAMES:
        if name not in sys.modules:
            sys.modules[name] = _permissive_module(name)
    sys.modules["torch"].nn = sys.modules["torch.nn"]
    sys.modules["torch.nn"].functional = sys.modules["torch.nn.functional"]
    sys.modules["PIL"].Image = sys.modules["PIL.Image"]
    sys.modules["torch"].Tensor = type("Tensor", (), {})
    sys.modules["torch"].__version__ = "0.0.0-stub"


def _evict_pathless_stubs(prefixes):
    for name in list(sys.modules):
        if not any(name == p or name.startswith(p + ".") for p in prefixes):
            continue
        mod = sys.modules[name]
        if getattr(mod, "__file__", None) is None and not hasattr(mod, "__path__"):
            del sys.modules[name]


def _fixture_bytes(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as fh:
        return fh.read()


def _upload(main, name: str, data: bytes | None = None):
    """A fastapi.UploadFile over fixture ``name`` (or explicit bytes)."""
    from fastapi import UploadFile

    return UploadFile(file=io.BytesIO(_fixture_bytes(name) if data is None else data), filename=name)


@pytest.fixture(scope="module")
def world():
    from tests.conftest import evict_pathless_shared_stubs

    evict_pathless_shared_stubs()
    _evict_pathless_stubs(("sklearn",))

    os.environ.setdefault("AUTH_SECRET", "mirror-suite-secret-0123456789abcdef0123456789abcdef")
    os.environ["DB_LOCAL"] = "true"
    os.environ.setdefault("DB_HOST", "localhost")
    os.environ.setdefault("DB_PORT", "5433")
    os.environ.setdefault("DB_USER", "test")
    os.environ.setdefault("DB_PASSWORD", "test")
    os.environ.setdefault("DB_NAME", "test")
    os.environ["OBJECT_STORAGE_TYPE"] = "minio"
    os.environ.setdefault("STORAGE_NAME", "test-bucket")
    os.environ.setdefault("STORAGE_HOST", "localhost:59999")
    os.environ.setdefault("MINIO_ROOT_USER", "test")
    os.environ.setdefault("MINIO_ROOT_PASSWORD", "test-secret")
    # upload_sheet() decides the embedding pair before creating the row and
    # answers 422 without one — the deployment's own configuration, not
    # this door's business, so give it a valid pair.
    os.environ["EMBEDDING_PROVIDER"] = "openai"
    os.environ["EMBEDDING_MODEL"] = "text-embedding-3-small"
    os.environ.setdefault("OPENAI_API_KEY", "sk-test-not-real")
    # The deployment under test IS the Mirror (only the mirror door open).
    previous_app = os.environ.get("LATENTLAB_APP")
    os.environ["LATENTLAB_APP"] = "mirror"

    _install_stubs()

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import shared.database.database as legacy_db
    from shared.database.database import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)
    old_session_local = legacy_db.SessionLocal
    legacy_db.SessionLocal = S  # get_database() reads this at call time

    # app_server/main.py imports its helpers as top-level `utils.*` /
    # `format.*`, so it must be imported with app_server/ first on sys.path
    # and without processing_server/ (whose own `utils` package would
    # shadow them). Restored at teardown so later suites that import
    # processing_server modules still can.
    saved_sys_path = list(sys.path)
    for mod in list(sys.modules):
        if (
            mod == "utils" or mod.startswith("utils.")
            or mod == "format" or mod.startswith("format.")
        ):
            del sys.modules[mod]
    sys.path = [p for p in sys.path if "processing_server" not in p]
    sys.path.insert(0, os.path.join(REPO, "app_server"))

    main = importlib.import_module("main")

    # Route the app's DB dependency at the SQLite session directly. Patching
    # shared.database.database.SessionLocal is not enough when the whole
    # suite runs in one process: an earlier module can have re-imported
    # that module, leaving `main` bound to a different module object than
    # the one patched here — and the merge endpoint then dials the real
    # Postgres at localhost:5432.
    def _sqlite_database():
        db = S(expire_on_commit=False)
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[main.get_database] = _sqlite_database

    # upload_sheet() persists the merged CSV to object storage by name.
    blobs = {}
    orig_upload_csv = main.upload_csv

    def _upload_csv(csv_string, name):
        blobs[name] = csv_string
        return True

    main.upload_csv = _upload_csv

    from fastapi.testclient import TestClient

    client = TestClient(main.app, raise_server_exceptions=False)

    current = {"user": None}
    main.app.dependency_overrides[main.get_current_user] = lambda: current["user"]

    yield {"main": main, "client": client, "current": current, "blobs": blobs, "S": S}

    main.app.dependency_overrides.pop(main.get_current_user, None)
    main.app.dependency_overrides.pop(main.get_database, None)
    main.upload_csv = orig_upload_csv
    legacy_db.SessionLocal = old_session_local
    sys.path[:] = saved_sys_path
    if previous_app is None:
        os.environ.pop("LATENTLAB_APP", None)
    else:
        os.environ["LATENTLAB_APP"] = previous_app


def _as_owner(world, user_id=1):
    world["current"]["user"] = types.SimpleNamespace(
        id=user_id, email=f"user{user_id}@example.com", settings=None
    )


def _as_anon(world):
    world["current"]["user"] = None


def _post(world, slug, **files):
    """POST the door with fixture files keyed by platform field name.
    Values are fixture names, or ``(filename, bytes)`` for ad-hoc content."""
    payload = {}
    for platform, spec in files.items():
        if isinstance(spec, tuple):
            payload[platform] = (spec[0], spec[1])
        else:
            payload[platform] = (spec, _fixture_bytes(spec))
    return world["client"].post(ENDPOINT, data={"slug": slug}, files=payload)


def _csv_rows(world, slug):
    body = world["blobs"][f"data/{slug}/converted_data.csv"]
    import csv as _csv

    lines = body.splitlines()
    assert lines[0] == CSV_HEADER
    return list(_csv.DictReader(io.StringIO(body)))


# ===========================================================================
# Parsers
# ===========================================================================

def test_youtube_html_reads_every_watch_cell_and_nothing_else(world):
    main = world["main"]
    rows = main.parse_youtube_html(_upload(main, "youtube_watch-history.html"))
    # 4 real watch cells; the empty right-hand cells and the "Products:"
    # caption cells (which are content-cells too) are not entries, and the
    # ad impression (its caption cell says "Details: From Google Ads") is
    # dropped exactly as the JSON export's is.
    assert "Some Product Advert" not in [r["title"] for r in rows]
    assert [r["title"] for r in rows] == [
        "How Lighthouses Were Built",
        "A Beginner's Guide to Sourdough",
        # A removed video: Takeout puts the URL where the title was.
        "https://www.youtube.com/watch?v=aaaaaaaaaa3",
        "手作りラジオの作り方",
    ]
    assert [r["link"] for r in rows] == [
        f"https://www.youtube.com/watch?v=aaaaaaaaaa{i}" for i in (1, 2, 3, 4)
    ]
    # English cells carry "Nov 5, 2024, 9:12:44 AM EST"; the non-English
    # cell carries "2024/12/21 15:45:12 JST" — both must land as MM-DD-YYYY.
    assert [r["date"] for r in rows] == ["11-05-2024", "08-19-2023", "01-09-2023", "12-21-2024"]
    assert {r["platform"] for r in rows} == {"YouTube"}
    assert all(r["description"] == "" and r["img_url"] == "" for r in rows)


def test_youtube_json_strips_the_locale_verb_and_drops_ads_and_removed_videos(world):
    main = world["main"]
    rows = main.parse_youtube_json(_upload(main, "youtube_watch-history.json"))
    # The ad ("From Google Ads") and the removed video (no titleUrl) are
    # gone; the two real views keep their titles minus the Takeout verb.
    assert [(r["title"], r["link"], r["date"]) for r in rows] == [
        ("How Lighthouses Were Built", "https://www.youtube.com/watch?v=aaaaaaaaaa1", "11-05-2024"),
        ("手作りラジオの作り方", "https://www.youtube.com/watch?v=aaaaaaaaaa4", "12-21-2024"),
    ]


@pytest.mark.parametrize(
    "raw, cleaned",
    [
        ("Watched How Lighthouses Were Built", "How Lighthouses Were Built"),
        ("Foo を視聴しました", "Foo"),
        ("Fooを視聴しました", "Foo"),
        ("  Watched   padded  ", "padded"),
        ("How Lighthouses Were Built angesehen", "How Lighthouses Were Built"),          # de
        ("Vous avez regardé How Lighthouses Were Built", "How Lighthouses Were Built"),  # fr
        ("Has visto How Lighthouses Were Built", "How Lighthouses Were Built"),          # es
        ("Assistiu a How Lighthouses Were Built", "How Lighthouses Were Built"),         # pt
        ("Hai guardato How Lighthouses Were Built", "How Lighthouses Were Built"),       # it
        # Only a leading verb is a verb; a title that merely contains the
        # word keeps it.
        ("I Watched Paint Dry", "I Watched Paint Dry"),
        ("", ""),
        (None, ""),
    ],
)
def test_clean_youtube_title(world, raw, cleaned):
    assert world["main"]._clean_youtube_title(raw) == cleaned


def test_tiktok_json_reads_the_watch_history_section(world):
    main = world["main"]
    rows = main.parse_tiktok_json(_upload(main, "tiktok_user_data.json"))
    assert [r["link"] for r in rows] == [
        f"https://www.tiktokv.com/share/video/700000000000000000{i}/" for i in (1, 2, 3)
    ]
    assert [r["date"] for r in rows] == ["11-05-2024", "11-05-2024", "08-19-2023"]
    assert {r["platform"] for r in rows} == {"TikTok"}
    # TikTok exports carry no title; the map gets it from enrichment.
    assert all(r["title"] == "" for r in rows)


def test_tiktok_json_without_a_watch_history_section_is_empty_not_an_error(world):
    main = world["main"]
    data = json.dumps({"Profile": {"Profile Info": {"App": 1}}}).encode()
    assert main.parse_tiktok_json(_upload(main, "user_data.json", data)) == []


def test_tiktok_txt_reads_date_link_pairs(world):
    main = world["main"]
    rows = main.parse_tiktok_txt(_upload(main, "tiktok_watch-history.txt"))
    assert [r["link"] for r in rows] == [
        f"https://www.tiktokv.com/share/video/700000000000000000{i}/" for i in (1, 2, 3)
    ]
    assert [r["date"] for r in rows] == ["11-05-2024", "11-05-2024", "08-19-2023"]


def test_netflix_csv_survives_the_bom_and_quoted_titles(world):
    main = world["main"]
    raw = _fixture_bytes("netflix_ViewingHistory.csv")
    assert raw.startswith(b"\xef\xbb\xbf"), "fixture must carry the BOM Netflix ships"
    rows = main.parse_netflix_csv(_upload(main, "netflix_ViewingHistory.csv"))
    # With the BOM read as part of the header the Title column is
    # "﻿Title" and every title comes back empty — the regression.
    assert [r["title"] for r in rows] == [
        "Harbor Lights: Season 2: The Lantern Keeper",
        "Orbit Kitchen: Episode 7, Part 1",
        "The Cartographer's Daughter",
    ]
    assert [r["date"] for r in rows] == ["02-14-2024", "02-12-2024", "02-09-2024"]
    assert {r["platform"] for r in rows} == {"Netflix"}


def test_netflix_account_wide_export_uses_start_time(world):
    """The GDPR ViewingActivity.csv (the file the upload screen names) has
    no Date column — its timestamp is Start Time."""
    main = world["main"]
    data = (
        "Profile Name,Start Time,Duration,Attributes,Title,Supplemental Video Type,Device Type,Bookmark,Latest Bookmark,Country\n"
        "Sam,2024-02-14 21:04:11,00:42:10,,Harbor Lights: Season 2: The Lantern Keeper,,Smart TV,00:42:10,00:42:10,US (United States)\n"
        "Sam,2024-02-09 19:00:00,00:01:30,Autoplayed: user action: None;,The Cartographer's Daughter,TRAILER,Smart TV,00:01:30,00:01:30,US (United States)\n"
    ).encode("utf-8")
    rows = main.parse_netflix_csv(_upload(main, "ViewingActivity.csv", data))
    assert [(r["title"], r["date"]) for r in rows] == [
        ("Harbor Lights: Season 2: The Lantern Keeper", "02-14-2024"),
        ("The Cartographer's Daughter", "02-09-2024"),
    ]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Nov 5, 2024, 9:12:44 AM EST", "11-05-2024"),        # Takeout HTML, en
        ("Aug 19, 2023, 6:40:07 PM EDT", "08-19-2023"),  # narrow no-break space
        ("2024-12-21T06:45:12.000Z", "12-21-2024"),           # Takeout JSON
        ("2024-11-05 09:12:44 UTC", "11-05-2024"),            # TikTok txt
        ("2024-11-05 09:12:44", "11-05-2024"),                # TikTok json
        ("2023-12-25 08:15:00 +0000 UTC", "12-25-2023"),      # TikTok, other sections
        ("2/14/24", "02-14-2024"),                            # Netflix
        ("2024/12/21 15:45:12 JST", "12-21-2024"),            # Takeout HTML, ja
        ("19-Apr-2001", "04-19-2001"),
        # Takeout HTML for accounts in other languages
        ("17 mars 2024, 15:45:12 UTC+1", "03-17-2024"),           # fr
        ("5 juin 2024, 09:12:44 UTC+2", "06-05-2024"),
        ("1 août 2024, 09:00:00 UTC+2", "08-01-2024"),
        ("3 de junio de 2024, 15:45:12 CEST", "06-03-2024"),      # es
        ("19 ene 2024, 08:15:00 CET", "01-19-2024"),
        ("17. März 2024, 15:45:12 MEZ", "03-17-2024"),            # de
        ("2 de outubro de 2024, 10:00:00 BRT", "10-02-2024"),     # pt
        ("12 dic 2024, 08:00:00 CET", "12-12-2024"),              # it/es
        ("2024年12月21日 15:45:12 JST", "12-21-2024"),              # ja long form
        ("2024. 12. 21. 오후 3:45:12 KST", "12-21-2024"),         # ko
        ("", ""),
        ("not a date", ""),
    ],
)
def test_parse_date_shapes(world, raw, expected):
    assert world["main"].parse_date(raw) == expected


def test_normalize_localized_date_leaves_english_alone(world):
    n = world["main"]._normalize_localized_date
    assert n("Nov 5, 2024, 9:12:44 AM EST") == "Nov 5, 2024, 9:12:44 AM"
    assert n("2024-11-05 09:12:44 UTC") == "2024-11-05 09:12:44"


def test_parse_date_is_silent(world, capsys):
    """It used to print every failed strptime for every row; a 50k-row
    export produced a million log lines and minutes of latency. Nor may it
    leak dateutil's UnknownTimezoneWarning per row for the "EDT"/"JST"
    abbreviations every Takeout HTML cell carries."""
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert world["main"].parse_date("Nov 5, 2024, 9:12:44 AM EST") == "11-05-2024"
        world["main"].parse_date("2024/12/21 15:45:12 JST")
        world["main"].parse_date("definitely not a date")
    out, err = capsys.readouterr()
    assert out == "" and err == ""
    assert [str(w.message) for w in caught] == []


def test_sort_and_limit_newest_first_then_evenly_sampled(world):
    main = world["main"]
    rows = [{"date": f"01-{d:02d}-2025"} for d in range(1, 11)] + [{"date": ""}]
    sorted_rows = main._sort_and_limit(rows)
    assert [r["date"] for r in sorted_rows[:3]] == ["01-10-2025", "01-09-2025", "01-08-2025"]
    assert sorted_rows[-1]["date"] == ""  # undated sinks to the end
    limited = main._sort_and_limit(rows, 4)
    assert len(limited) == 4
    assert limited[0]["date"] == "01-10-2025"
    # A zero or negative cap used to be a ZeroDivisionError; it means "no cap".
    assert len(main._sort_and_limit(rows, 0)) == len(rows)
    assert len(main._sort_and_limit(rows, -3)) == len(rows)


# ===========================================================================
# The door itself
# ===========================================================================

def test_happy_path_html_json_csv(world):
    _as_owner(world)
    slug = "mirror-happy-html"
    before = set(glob.glob("/tmp/algorithmic_mirror_*"))
    r = _post(
        world, slug,
        youtube="youtube_watch-history.html",
        tiktok="tiktok_user_data.json",
        netflix="netflix_ViewingHistory.csv",
    )
    assert r.status_code == 200, r.text
    # The door answers the dataset's identity (slug + id), not a bare true,
    # since the slug hardening: the client only reads the status.
    body = r.json()
    assert body["status"] == "success" and body["slug"] == slug
    assert isinstance(body["dataset_id"], int)

    rows = _csv_rows(world, slug)
    assert len(rows) == 4 + 3 + 3
    assert {r["group"] for r in rows} == {"YouTube", "TikTok", "Netflix"}
    # Platform order is YouTube, TikTok, Netflix; within a platform newest
    # first — the map's timeline relies on the date column being MM-DD-YYYY.
    yt = [r for r in rows if r["group"] == "YouTube"]
    assert [r["date"] for r in yt] == ["12-21-2024", "11-05-2024", "08-19-2023", "01-09-2023"]
    assert yt[1]["title"] == "How Lighthouses Were Built"
    assert yt[1]["link"] == "https://www.youtube.com/watch?v=aaaaaaaaaa1"
    nf = [r for r in rows if r["group"] == "Netflix"]
    assert nf[0]["title"] == "Harbor Lights: Season 2: The Lantern Keeper"

    # The dataset row the processing server will pick up.
    from shared.database.database import Dataset

    s = world["S"]()
    try:
        ds = s.query(Dataset).filter(Dataset.slug == slug).one()
    finally:
        s.close()
    assert ds.name == f"Algorithmic Mirror: {slug}"
    assert ds.notes == "algorithmic_mirror_dataset"
    assert ds.data_type == "csv"
    assert ds.owner_id == "1"
    assert ds.public is False

    # No more debugging dump of the whole export into the container's /tmp.
    assert set(glob.glob("/tmp/algorithmic_mirror_*")) == before


def test_happy_path_json_txt_csv_and_tiktok_limit(world):
    _as_owner(world)
    slug = "mirror-happy-json"
    r = world["client"].post(
        ENDPOINT,
        data={"slug": slug, "max_tiktok_upload": "2"},
        files={
            "youtube": ("watch-history.json", _fixture_bytes("youtube_watch-history.json")),
            "tiktok": ("Watch History.txt", _fixture_bytes("tiktok_watch-history.txt")),
            "netflix": ("NetflixViewingHistory.csv", _fixture_bytes("netflix_ViewingHistory.csv")),
        },
    )
    assert r.status_code == 200, r.text
    rows = _csv_rows(world, slug)
    by_group = {}
    for row in rows:
        by_group.setdefault(row["group"], []).append(row)
    assert len(by_group["YouTube"]) == 2   # ad + removed video dropped
    assert len(by_group["TikTok"]) == 2    # max_tiktok_upload honoured
    assert len(by_group["Netflix"]) == 3
    assert by_group["YouTube"][0]["title"] == "手作りラジオの作り方"


@pytest.mark.parametrize("bad", ["0", "-1"])
def test_non_positive_limit_is_422(world, bad):
    """max_tiktok_upload=0 was a ZeroDivisionError (500); -1 emptied the
    rows after parsing and produced "No watch history found in ." """
    _as_owner(world)
    r = world["client"].post(
        ENDPOINT,
        data={"slug": f"mirror-limit-{bad}", "max_tiktok_upload": bad},
        files={"tiktok": ("user_data.json", _fixture_bytes("tiktok_user_data.json"))},
    )
    assert r.status_code == 422
    assert r.json()["detail"] == f"max_tiktok_upload must be a positive integer (got {bad})."


def test_single_platform_is_enough(world):
    _as_owner(world)
    r = _post(world, "mirror-netflix-only", netflix="netflix_ViewingHistory.csv")
    assert r.status_code == 200, r.text
    assert len(_csv_rows(world, "mirror-netflix-only")) == 3


def test_anonymous_is_401_before_any_parsing(world):
    _as_anon(world)
    r = _post(world, "mirror-anon", youtube="youtube_watch-history.html")
    assert r.status_code == 401
    assert r.json()["detail"] == "Authentication required to upload datasets"
    assert "data/mirror-anon/converted_data.csv" not in world["blobs"]


def test_no_files_is_422(world):
    _as_owner(world)
    r = world["client"].post(ENDPOINT, data={"slug": "mirror-nothing"})
    assert r.status_code == 422
    assert "at least one" in r.json()["detail"]


def test_wrong_file_type_is_400_not_a_200_with_an_error_key(world):
    """The old handler returned HTTP 200 {"error": ...}; the client checks
    the status and navigated to /upload-progress for a dataset that was
    never created."""
    _as_owner(world)
    r = _post(world, "mirror-badtype", youtube=("watch-history.zip", b"PK\x03\x04"))
    assert r.status_code == 400
    assert "Unsupported YouTube file type '.zip'" in r.json()["detail"]
    assert ".html, .json" in r.json()["detail"]
    assert "data/mirror-badtype/converted_data.csv" not in world["blobs"]


def test_unreadable_export_is_422_naming_the_platform(world):
    _as_owner(world)
    r = _post(world, "mirror-broken", youtube=("watch-history.json", b"{not json"))
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "Could not read the YouTube export" in detail
    assert "watch-history.json" in detail


def test_exports_with_no_history_are_422(world):
    _as_owner(world)
    r = _post(
        world, "mirror-empty",
        youtube=("watch-history.json", b"[]"),
        tiktok=("user_data.json", json.dumps({"Profile": {}}).encode()),
    )
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail.startswith("No watch history found in YouTube, TikTok")
    assert "data/mirror-empty/converted_data.csv" not in world["blobs"]


def test_one_empty_platform_alongside_a_full_one_still_builds(world):
    _as_owner(world)
    r = _post(
        world, "mirror-partial",
        youtube=("watch-history.json", b"[]"),
        netflix="netflix_ViewingHistory.csv",
    )
    assert r.status_code == 200, r.text
    assert len(_csv_rows(world, "mirror-partial")) == 3


def test_door_is_closed_where_the_deployment_does_not_open_it(world):
    """ADR-074: filescape on the web opens no ingest door; the route
    dependency answers 404 before the handler runs."""
    _as_owner(world)
    os.environ["LATENTLAB_APP"] = "filescape"
    try:
        r = _post(world, "mirror-closed", netflix="netflix_ViewingHistory.csv")
    finally:
        os.environ["LATENTLAB_APP"] = "mirror"
    assert r.status_code == 404
    assert "does not provide the 'mirror' upload method" in r.json()["detail"]


def test_mirror_deployment_publishes_only_the_mirror_door(world):
    """What the upload page renders comes from this list; on the Mirror it
    must be exactly the social-media door."""
    r = world["client"].get("/v1/app")
    assert r.status_code == 200, r.text
    assert r.json()["allowed_upload_methods"] == ["mirror"]

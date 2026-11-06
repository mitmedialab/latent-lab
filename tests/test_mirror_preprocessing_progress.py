"""Algorithmic Mirror preprocessing (processing server): the Enrich and
Harmonise stages report progress and never block the event loop.

Before this, `algorithmic_preprocessing_pipeline` ran both stages — a
metadata fetch per video and one LLM call per row, often an hour for a
real export — before the pipeline's first `send_progress_update`, so the
home-screen tile sat on "pending" with no bar the whole time, and the
synchronous thread-pool waits ran ON the processing server's asyncio loop,
which also serves the progress HTTP API and the WebSocket (hence the
browser's 1006 reconnect loop during a Mirror build).

The network-bound per-platform pipelines are replaced with stubs here; the
subject is the orchestration: the sequence of progress reports, that they
are monotonic within a stage, that harmonisation is batched, and that the
event loop stays responsive while the sync work runs.
"""
from __future__ import annotations

import asyncio
import importlib
import os
import sys
import types

import pytest

pd = pytest.importorskip("pandas")

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PS = os.path.join(REPO, "processing_server")


@pytest.fixture()
def pipeline(monkeypatch):
    """Import the real pipeline module with its network/heavy edges stubbed."""
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    monkeypatch.syspath_prepend(PS)

    # processing_server/utils/data.py drags in GCP + PyMuPDF + Docling; the
    # pipeline only takes get_data_from_csv from it.
    utils_pkg = types.ModuleType("utils")
    utils_pkg.__path__ = [os.path.join(PS, "utils")]
    utils_data = types.ModuleType("utils.data")
    utils_data.get_data_from_csv = lambda ds: list(ds.rows)
    monkeypatch.setitem(sys.modules, "utils", utils_pkg)
    monkeypatch.setitem(sys.modules, "utils.data", utils_data)

    pw = types.ModuleType("playwright")
    pw_async = types.ModuleType("playwright.async_api")
    pw_async.async_playwright = None  # never reached: process_tiktok_df_async is stubbed below
    monkeypatch.setitem(sys.modules, "playwright", pw)
    monkeypatch.setitem(sys.modules, "playwright.async_api", pw_async)

    for name in list(sys.modules):
        if name == "algorithmic_mirror" or name.startswith("algorithmic_mirror."):
            monkeypatch.delitem(sys.modules, name)
    mod = importlib.import_module("algorithmic_mirror.algorithmic_preprocessing_pipeline")

    # The module binds these by name at import (`from x import y`), so patch
    # its own references rather than the source packages.
    uploaded = {}
    monkeypatch.setattr(
        mod, "upload_csv",
        lambda csv_string, name: uploaded.__setitem__(name, csv_string) or True,
    )
    calls = []

    def fake_chat(**kw):
        calls.append(kw["model"])
        return "harmonised: " + kw["messages"][1]["content"].split("Title: ")[1].split("\n")[0]

    monkeypatch.setattr(mod, "get_chat_completion_response", fake_chat)
    # The deployment's configured chat model — never a hard-coded name.
    monkeypatch.setattr(mod, "get_chat_model", lambda: "deployment-chat-model")
    mod._test_calls = calls

    # Per-platform enrichment: identity over the frame, with the TikTok
    # stage exercising its progress callback per row.
    def identity_df(df, *a, **k):
        return pd.DataFrame(df.to_dict("records"), columns=["title", "text", "date", "link", "image", "group"])

    async def tiktok_async(df, logger, concurrency=5, on_progress=None):
        rows = df.to_dict("records")
        for i in range(len(rows)):
            if on_progress:
                await on_progress(i + 1, len(rows))
        return pd.DataFrame(rows, columns=["title", "text", "date", "link", "image", "group"])

    monkeypatch.setattr(mod, "process_youtube_df", identity_df)
    monkeypatch.setattr(mod, "process_netflix_df", identity_df)
    monkeypatch.setattr(mod, "process_tiktok_df_async", tiktok_async)
    monkeypatch.setattr(mod, "HARMONIZE_BATCH", 4)
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    monkeypatch.delenv("TMDB_API_TOKEN", raising=False)
    return mod, uploaded


def _dataset(n_yt=3, n_tt=5, n_nf=2):
    rows = []
    for i in range(n_yt):
        rows.append({"title": f"yt{i}", "text": "", "date": "05-28-2025", "group": "YouTube", "image": "", "link": f"https://www.youtube.com/watch?v={i}"})
    for i in range(n_tt):
        # A caption, as oEmbed returns it: a row with none is dropped as
        # content-free before harmonisation.
        rows.append({"title": "", "text": f"tt caption {i}", "date": "06-27-2025", "group": "TikTok", "image": "", "link": f"https://www.tiktokv.com/share/video/{i}/"})
    for i in range(n_nf):
        rows.append({"title": f"nf{i}", "text": "", "date": "06-03-2025", "group": "Netflix", "image": "", "link": ""})
    return types.SimpleNamespace(slug="mirror-test", rows=rows)


def test_reports_every_stage_in_order_and_monotonically(pipeline):
    mod, uploaded = pipeline
    reports = []

    async def report(step_key, fraction=None, message=None):
        reports.append((step_key, fraction, message))

    asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(), report=report))

    keys = [r[0] for r in reports]
    assert keys[0] == "ENRICHING" and keys[-1] == "HARMONIZING"
    assert keys == sorted(keys, key=lambda k: ["ENRICHING", "HARMONIZING"].index(k))  # never goes back
    enrich = [r for r in reports if r[0] == "ENRICHING"]
    harm = [r for r in reports if r[0] == "HARMONIZING"]
    # 10 rows: 3 YouTube, 5 TikTok, 2 Netflix. The bar advances by row
    # weight — YouTube start 0/10, TikTok 3/10 .. 8/10 per video, Netflix 8/10.
    assert [round(r[1], 2) for r in enrich] == [0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.8]
    assert enrich[0][2] == "Fetching titles and descriptions · 3 YouTube videos"
    assert enrich[3][2] == "Fetching titles and descriptions · 2/5 TikTok videos"
    assert enrich[-1][2] == "Fetching titles and descriptions · 2 Netflix titles"
    # Harmonisation in batches of 4 over 10 rows: 0, 4, 8, 10.
    assert [round(r[1], 2) for r in harm] == [0.0, 0.4, 0.8, 1.0]
    assert harm[-1][2] == "Rewriting descriptions into one common form · 10/10"

    csv = uploaded["data/mirror-test/converted_data.csv"]
    # Every row went through harmonisation (harmonize_text strips the
    # result, so an untitled TikTok row reads just "harmonised:").
    assert csv.count("harmonised") == 10
    assert "harmonised: yt0" in csv and "harmonised: nf1" in csv
    # Every call went to the deployment's chat model, not "gpt-4o".
    assert set(mod._test_calls) == {"deployment-chat-model"} and len(mod._test_calls) == 10


def test_a_provider_that_rejects_every_row_is_reported_once_and_not_retried_per_row(pipeline, caplog):
    """A Mirror deployment: CHAT_PROVIDER=anthropic while the code sent
    "gpt-4o" — a 404 per row, 2000 times. Now the first all-failed batch
    stops the rewrite, the raw text is kept, and the log says why once."""
    mod, uploaded = pipeline
    import logging

    def always_404(**kw):
        raise RuntimeError('Anthropic API error: 404, {"message":"model: gpt-4o"}')

    mod.get_chat_completion_response = always_404
    reports = []

    async def report(step_key, fraction=None, message=None):
        reports.append((step_key, fraction))

    with caplog.at_level(logging.WARNING):
        asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(3, 5, 2), report=report))

    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "every row in the first batch failed" in errors[0]
    assert "CHAT_PROVIDER / CHAT_MODEL" in errors[0] and "404" in errors[0]
    # No per-row error lines (the old behaviour) — one warning for the batch,
    # one summary, and the raw text is what gets embedded.
    assert sum("kept their raw text" in r.getMessage() for r in caplog.records) == 1
    csv = uploaded["data/mirror-test/converted_data.csv"]
    assert "harmonised" not in csv and "yt0" in csv
    assert reports[-1] == ("HARMONIZING", 1.0)


def test_partial_failures_keep_raw_text_for_those_rows_only(pipeline):
    mod, uploaded = pipeline
    real = mod.get_chat_completion_response

    def flaky(**kw):
        if "yt1" in kw["messages"][1]["content"]:
            raise RuntimeError("rate limited")
        return real(**kw)

    mod.get_chat_completion_response = flaky
    asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(3, 0, 0), report=None))
    csv = uploaded["data/mirror-test/converted_data.csv"]
    assert "harmonised: yt0" in csv and "harmonised: yt2" in csv
    assert "harmonised: yt1" not in csv


def test_event_loop_stays_responsive_during_sync_stages(pipeline):
    """The thread-pool stages used to run on the loop itself; a heartbeat
    task must keep ticking while they run."""
    mod, _ = pipeline
    import time

    def slow_identity(df, *a, **k):
        time.sleep(0.3)  # simulates the network-bound thread pool
        return pd.DataFrame(df.to_dict("records"), columns=["title", "text", "date", "link", "image", "group"])

    async def main():
        ticks = 0

        async def heartbeat():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.02)
                ticks += 1

        hb = asyncio.create_task(heartbeat())
        mod.process_youtube_df = slow_identity
        mod.process_netflix_df = slow_identity
        await mod.algorithmic_preprocessing_pipeline(_dataset(), report=None)
        hb.cancel()
        return ticks

    ticks = asyncio.run(main())
    # ~0.6s of sync work → dozens of ticks if the loop was free; ~0 if not.
    assert ticks >= 10, f"event loop was blocked (only {ticks} heartbeat ticks)"


def test_empty_export_still_completes(pipeline):
    mod, uploaded = pipeline
    reports = []

    async def report(step_key, fraction=None, message=None):
        reports.append((step_key, fraction))

    rows = asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(0, 0, 0), report=report))
    assert reports[0] == ("ENRICHING", 1.0)
    assert reports[-1] == ("HARMONIZING", 0.0)
    assert "data/mirror-test/converted_data.csv" in uploaded
    assert rows == []


def test_returns_the_enriched_rows_exactly_as_a_read_back_would(pipeline):
    """On GCS the pipeline's read-back of converted_data.csv, right after
    this stage overwrote it, returned the cached raw export: every row
    reached the embedder as "nan" and the map
    collapsed to one point per platform. The stage now hands its rows over
    directly, parsed the way utils.data.get_data_from_csv parses the file."""
    import io

    mod, uploaded = pipeline
    rows = asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(3, 5, 2), report=None))
    stored = pd.read_csv(
        io.StringIO(uploaded["data/mirror-test/converted_data.csv"])
    ).to_dict(orient="records")
    assert len(rows) == 10
    assert repr(rows) == repr(stored)  # NaN-safe: empty cells are NaN on both sides
    assert all(str(r["text"]).startswith("harmonised") for r in rows)


def test_rows_are_handed_over_even_if_saving_the_csv_fails(pipeline, caplog):
    import logging

    mod, _ = pipeline
    mod.upload_csv = lambda csv_string, name: False
    with caplog.at_level(logging.ERROR):
        rows = asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(3, 0, 0), report=None))
    assert [r["text"] for r in rows] == ["harmonised: yt0", "harmonised: yt1", "harmonised: yt2"]
    assert any("Could not save the enriched CSV" in r.getMessage() for r in caplog.records)


def test_missing_api_keys_are_warned_once_not_fatal(pipeline, caplog):
    mod, _ = pipeline
    import logging

    with caplog.at_level(logging.WARNING):
        asyncio.run(mod.algorithmic_preprocessing_pipeline(_dataset(), report=None))
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("YOUTUBE_API_KEY is not set" in w for w in warnings)
    assert any("TMDB_API_TOKEN is not set" in w for w in warnings)


@pytest.mark.parametrize(
    "step, total, fraction, expected",
    [
        (1, 12, None, 8),     # historical: step counted as done once entered
        (12, 12, None, 100),
        (1, 12, 0.0, 0),      # fractional: step 1 just started
        (1, 12, 0.5, 4),
        (1, 12, 1.0, 8),      # == historical value for that step
        (1, 12, 1.7, 8),      # clamped
        (1, 12, -1, 0),
    ],
)
def test_progress_percent(step, total, fraction, expected):
    """The helper lives in dataset_processor, which is heavy to import;
    it is pure, so evaluate its source directly."""
    import ast

    src = open(os.path.join(PS, "dataset_processor.py")).read()
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "progress_percent")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "dataset_processor.py", "exec"), ns)
    assert ns["progress_percent"](step, total, fraction) == expected

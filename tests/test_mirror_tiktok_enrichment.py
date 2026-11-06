"""TikTok captions come from oEmbed (one small request per unique video, no
browser): @handles are cut before anything else sees the caption, the
creator's name is never kept, and views of videos with no caption (deleted,
private) or past the time budget are dropped."""

import asyncio
import importlib
import logging
import os
import sys

import pandas as pd
import pytest

PS = os.path.join(os.path.dirname(__file__), "..", "processing_server")
pytest.importorskip("aiohttp")


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def json(self, content_type=None):
        return self.body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    """oEmbed by video ID: a dict of id → (status, body)."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def get(self, url, params=None, timeout=None):
        vid = params["url"].rsplit("/", 1)[-1]
        assert params["url"] == f"https://www.tiktok.com/video/{vid}"
        self.asked.append(vid)
        status, body = self.answers.get(vid, (404, {}))
        return FakeResponse(status, body)


@pytest.fixture
def mod(monkeypatch):
    if PS not in sys.path:
        monkeypatch.syspath_prepend(PS)
    for name in list(sys.modules):
        if name == "algorithmic_mirror" or name.startswith("algorithmic_mirror."):
            monkeypatch.delitem(sys.modules, name)
    return importlib.import_module("algorithmic_mirror.tiktok_pipeline")


def views(*ids):
    return pd.DataFrame(
        [{"title": float("nan"), "text": "", "date": "2026-01-02 03:04:05",
          "link": f"https://www.tiktokv.com/share/video/{i}/", "image": "", "group": "TikTok"}
         for i in ids]
    )


def test_video_id_from_any_link(mod):
    assert mod.video_id("https://www.tiktokv.com/share/video/7339142717907176705/") == "7339142717907176705"
    assert mod.video_id("https://www.tiktok.com/@someone/video/7000000000000000001?lang=en") == "7000000000000000001"
    assert mod.video_id("https://example.com/") == ""


def test_captions_without_handles_or_creators_and_dead_videos_dropped(mod):
    session = FakeSession({
        "7000000000000000001": (200, {"title": "pasta night @chef.jo #cooking",
                                      "author_name": "Jo Private", "thumbnail_url": "https://img/1"}),
        "7000000000000000002": (400, {"message": "Something went wrong"}),
    })
    progress = []

    async def on_progress(done, total):
        progress.append((done, total))

    # 001 watched twice: asked once, both views kept.
    out = asyncio.run(mod.process_tiktok_df_async(
        views("7000000000000000001", "7000000000000000001", "7000000000000000002"),
        logging.getLogger("t"), on_progress=on_progress, session=session))
    assert sorted(session.asked) == ["7000000000000000001", "7000000000000000002"]
    assert list(out["text"]) == ["pasta night #cooking"] * 2
    assert "Jo Private" not in out.to_string()
    assert list(out["image"]) == ["https://img/1"] * 2
    assert progress[-1] == (2, 2)


def test_retries_a_throttled_answer(mod, monkeypatch):
    calls = {"n": 0}

    class Flaky(FakeSession):
        def get(self, url, params=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return FakeResponse(429, {})
            return FakeResponse(200, {"title": "a cat"})

    async def no_sleep(_):
        return None

    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)
    out = asyncio.run(mod.process_tiktok_df_async(views("7000000000000000009"),
                                                  logging.getLogger("t"), session=Flaky({})))
    assert list(out["text"]) == ["a cat"]


def test_videos_past_the_budget_are_not_asked(mod, monkeypatch):
    monkeypatch.setenv("TIKTOK_ENRICH_BUDGET_SEC", "1")
    clock = iter([0.0])
    monkeypatch.setattr(mod, "_now", lambda: next(clock, 5.0))
    session = FakeSession({"7000000000000000001": (200, {"title": "x"})})
    out = asyncio.run(mod.process_tiktok_df_async(views("7000000000000000001"),
                                                  logging.getLogger("t"), session=session))
    assert out.empty and session.asked == []

"""TikTok enrichment is fast and good enough (the user asked for speed over
completeness): pages are read at domcontentloaded with a short timeout,
videos the time budget does not reach are never loaded, and a video left
without a caption is dropped rather than entering the map as filler."""

import asyncio
import importlib
import logging
import os
import sys
import types

import pandas as pd
import pytest

PS = os.path.join(os.path.dirname(__file__), "..", "processing_server")


class FakePage:
    def __init__(self, captions, link_log):
        self.captions = captions
        self.link_log = link_log
        self.url = None

    async def route(self, pattern, handler):
        pass

    async def goto(self, link, wait_until=None, timeout=None):
        assert wait_until == "domcontentloaded"
        self.link_log.append(link)
        caption = self.captions.get(link)
        if caption is None:
            raise RuntimeError("Page.goto: Timeout 12000ms exceeded.\nCall log: ...")
        self.url = link

    async def query_selector(self, selector):
        caption = self.captions[self.url]

        class Meta:
            async def get_attribute(_, name):
                return caption if "description" in selector else "https://img/" + self.url[-1]

        return Meta()

    async def close(self):
        pass


@pytest.fixture
def tiktok(monkeypatch):
    if PS not in sys.path:
        monkeypatch.syspath_prepend(PS)
    state = {"captions": {}, "loaded": []}

    class FakeBrowser:
        async def new_page(self):
            return FakePage(state["captions"], state["loaded"])

        async def close(self):
            pass

    class FakePW:
        async def __aenter__(self):
            return types.SimpleNamespace(
                chromium=types.SimpleNamespace(launch=lambda **kw: _ready(FakeBrowser()))
            )

        async def __aexit__(self, *a):
            return False

    async def _ready(value):
        return value

    pw = types.ModuleType("playwright")
    pw_async = types.ModuleType("playwright.async_api")
    pw_async.async_playwright = lambda: FakePW()
    monkeypatch.setitem(sys.modules, "playwright", pw)
    monkeypatch.setitem(sys.modules, "playwright.async_api", pw_async)
    for name in list(sys.modules):
        if name == "algorithmic_mirror" or name.startswith("algorithmic_mirror."):
            monkeypatch.delitem(sys.modules, name)
    mod = importlib.import_module("algorithmic_mirror.tiktok_pipeline")
    return mod, state


def rows(*links):
    return pd.DataFrame(
        [{"title": float("nan"), "text": "", "date": "2026-01-02 03:04:05",
          "link": l, "image": "", "group": "TikTok"} for l in links]
    )


def test_keeps_captioned_videos_and_drops_the_rest(tiktok, monkeypatch):
    mod, state = tiktok
    state["captions"] = {"https://t/1": "cooking pasta", "https://t/2": ""}
    progress = []

    async def on_progress(done, total):
        progress.append((done, total))

    out = asyncio.run(
        mod.process_tiktok_df_async(rows("https://t/1", "https://t/2", "https://t/3"),
                                    logging.getLogger("t"), on_progress=on_progress)
    )
    assert list(out["text"]) == ["cooking pasta"]
    assert list(out["image"]) == ["https://img/1"]
    assert progress[-1] == (3, 3)  # every video moves the tile, kept or not


def test_videos_past_the_budget_are_never_loaded(tiktok, monkeypatch):
    mod, state = tiktok
    state["captions"] = {"https://t/1": "a", "https://t/2": "b"}
    monkeypatch.setenv("TIKTOK_ENRICH_BUDGET_SEC", "1")
    clock = iter([0.0])
    monkeypatch.setattr(mod, "_now", lambda: next(clock, 5.0))
    out = asyncio.run(
        mod.process_tiktok_df_async(rows("https://t/1", "https://t/2"), logging.getLogger("t"))
    )
    assert out.empty
    assert state["loaded"] == []


def test_settings_come_from_the_environment(tiktok, monkeypatch):
    mod, _ = tiktok
    monkeypatch.setenv("TIKTOK_PAGE_TIMEOUT_MS", "5000")
    monkeypatch.setenv("TIKTOK_CONCURRENCY", "3")
    monkeypatch.setenv("TIKTOK_ENRICH_BUDGET_SEC", "0")
    assert mod._settings() == (5000, 3, 0)

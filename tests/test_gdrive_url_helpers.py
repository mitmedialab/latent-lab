"""Google Drive live-source: URL parsing, view-link helper, and the
registry spec. Loads shared.live_sources via a minimal shim so we don't
execute shared/__init__.py's heavy imports.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def live_sources(monkeypatch):
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    shared_pkg = types.ModuleType("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
    monkeypatch.setitem(sys.modules, "shared", shared_pkg)
    spec = importlib.util.spec_from_file_location(
        "shared.live_sources",
        os.path.join(REPO_ROOT, "shared", "live_sources.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "shared.live_sources", mod)
    spec.loader.exec_module(mod)
    return mod


def test_extract_folder_id_standard_url(live_sources):
    fid = live_sources.extract_drive_folder_id(
        "https://drive.google.com/drive/folders/1AbC_dEfG-hIjKlMnOp?usp=sharing"
    )
    assert fid == "1AbC_dEfG-hIjKlMnOp"


def test_extract_folder_id_with_user_segment(live_sources):
    fid = live_sources.extract_drive_folder_id(
        "https://drive.google.com/drive/u/0/folders/1AbC_dEfG-hIjKlMnOp"
    )
    assert fid == "1AbC_dEfG-hIjKlMnOp"


def test_extract_folder_id_bare_id(live_sources):
    assert (
        live_sources.extract_drive_folder_id("1AbC_dEfG-hIjKlMnOp")
        == "1AbC_dEfG-hIjKlMnOp"
    )


def test_extract_folder_id_rejects_garbage(live_sources):
    assert live_sources.extract_drive_folder_id("https://example.com/") is None
    assert live_sources.extract_drive_folder_id("") is None
    assert live_sources.extract_drive_folder_id(None) is None


def test_view_url(live_sources):
    assert (
        live_sources.gdrive_file_view_url("FILEID")
        == "https://drive.google.com/file/d/FILEID/view"
    )
    assert live_sources.gdrive_file_view_url("") is None


def test_registry_spec_registered(live_sources):
    spec = live_sources.get_source_spec("gdrive")
    assert spec is not None
    assert spec.materialises_on_disk is True
    assert spec.accepts_push is False
    assert spec.supports_webhooks is False
    assert spec.impl == "live_sources.google_drive_adapter:GDriveSourceAdapter"

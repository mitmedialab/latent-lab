"""The legacy drain's choice of files for process_queue
(``processing_server/utils/live_dispatch.py``): a URL source's modified
files ride with the new ones; a local folder's never do."""

from __future__ import annotations

import importlib.util
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "live_dispatch",
    os.path.join(REPO_ROOT, "processing_server", "utils", "live_dispatch.py"),
)
ld = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ld)  # type: ignore[union-attr]


def _changes(new, modified):
    return {"new_files": list(new), "modified_files": list(modified), "deleted_files": [], "renamed_files": []}


def test_url_source_dispatches_modified_files_after_the_new_ones():
    changes = _changes(["/w/new.md"], ["/w/edited.md", "/w/other.md"])
    assert ld.files_to_ingest(changes, "git") == ["/w/new.md", "/w/edited.md", "/w/other.md"]


def test_url_source_does_not_repeat_a_file_staged_as_both():
    changes = _changes(["/w/a.md", "/w/b.md"], ["/w/b.md", "/w/a.md", "/w/c.md"])
    assert ld.files_to_ingest(changes, "gdrive") == ["/w/a.md", "/w/b.md", "/w/c.md"]


def test_local_folder_keeps_modified_files_undispatched():
    """A watchdog modified event fires on every save under a watched
    folder; dispatching it would re-embed on every keystroke."""
    changes = _changes(["/data/new.txt"], ["/data/edited.txt"])
    assert ld.files_to_ingest(changes, None) == ["/data/new.txt"]
    assert ld.files_to_ingest(changes, "") == ["/data/new.txt"]


def test_nothing_staged_dispatches_nothing():
    assert ld.files_to_ingest(_changes([], []), "git") == []
    assert ld.files_to_ingest({}, "git") == []
    assert ld.files_to_ingest(_changes([], ["/w/edited.md"]), "git") == ["/w/edited.md"]


def test_a_source_without_a_token_is_never_suppressed():
    # None == None used to skip every tokenless source on every pass.
    assert ld.decrypt_suppressed({}, 4, None) is False
    assert ld.decrypt_suppressed({9: "enc::x"}, 4, None) is False


def test_only_the_ciphertext_that_failed_is_suppressed():
    failed = {4: "enc::old"}
    assert ld.decrypt_suppressed(failed, 4, "enc::old") is True
    assert ld.decrypt_suppressed(failed, 4, "enc::new") is False  # re-authorised
    # A token that failed and was then removed is a different state too.
    assert ld.decrypt_suppressed(failed, 4, None) is False
    assert ld.decrypt_suppressed({4: None}, 4, None) is True


def test_file_change_notices_carry_counts_not_paths():
    """Every connected socket receives these broadcasts; the staged paths
    are absolute server paths of a private dataset's files."""
    assert ld.file_change_notice("new_files", 7, 3) == {"type": "new_files", "dataset_id": 7, "new_count": 3}
    assert ld.file_change_notice("deleted_files", 7, 1) == {"type": "deleted_files", "dataset_id": 7, "deleted_count": 1}
    assert ld.file_change_notice("renamed_files", 7, 0) == {"type": "renamed_files", "dataset_id": 7, "renamed_count": 0}
    notice = ld.file_change_notice("new_files", 7, 2)
    assert not any(isinstance(v, (list, tuple)) for v in notice.values())


def test_file_change_notice_refuses_an_unknown_kind():
    import pytest

    with pytest.raises(ValueError):
        ld.file_change_notice("modified_files", 7, 1)

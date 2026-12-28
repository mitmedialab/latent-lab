"""Path semantics for the live-folder picker (app_server/live_folder_browse.py).

Covers the navigation rules behind GET /live-folders,
PATCH /live-folders/root, and POST /create-live-dataset:

- root resolution (env vs SystemSettings override vs Docker mount)
- containment (traversal, absolute-path, sibling-prefix, symlink escape)
- breadcrumb construction in both free-nav and confined modes
- subfolder listing (sorting, hidden entries, counts)

main.py can't be imported here (heavy deps), so the pure logic lives in
its own module — same convention as the other contract tests.
"""

import os
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "app_server"))

import live_folder_browse as lfb  # noqa: E402


# ── resolve_root ──


def test_unconfigured_returns_none():
    assert lfb.resolve_root(None, None, False) is None
    assert lfb.resolve_root("", None, False) is None


def test_docker_mount_pins_root_and_disables_editing():
    root, editable = lfb.resolve_root("/Users/example/Desktop", None, True)
    assert root == lfb.DOCKER_MOUNT
    assert editable is False


def test_docker_mount_ignores_override():
    root, _ = lfb.resolve_root("/Users/example/Desktop", "/somewhere/else", True)
    assert root == lfb.DOCKER_MOUNT


def test_native_uses_env_when_no_override(tmp_path):
    root, editable = lfb.resolve_root(str(tmp_path), None, False)
    assert root == os.path.realpath(str(tmp_path))
    assert editable is True


def test_native_override_wins(tmp_path):
    override = tmp_path / "custom"
    override.mkdir()
    root, editable = lfb.resolve_root("/Users/example/Desktop", str(override), False)
    assert root == os.path.realpath(str(override))
    assert editable is True


def test_native_expands_home_and_vars(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    root, _ = lfb.resolve_root("$HOME/Desktop", None, False)
    assert root == os.path.realpath(os.path.join(str(tmp_path), "Desktop"))
    root, _ = lfb.resolve_root("~/Desktop", None, False)
    assert root == os.path.realpath(os.path.join(str(tmp_path), "Desktop"))


# ── ensure_within ──


@pytest.fixture()
def tree(tmp_path):
    """root/  sub/  sub/deep/  sibling-prefix dir  outside/"""
    root = tmp_path / "data"
    (root / "sub" / "deep").mkdir(parents=True)
    (tmp_path / "data-evil").mkdir()
    (tmp_path / "outside").mkdir()
    return tmp_path, os.path.realpath(str(root))


def test_within_accepts_root_itself(tree):
    _, root = tree
    assert lfb.ensure_within(root, root) == root


def test_within_accepts_nested(tree):
    _, root = tree
    deep = os.path.join(root, "sub", "deep")
    assert lfb.ensure_within(root, deep) == os.path.realpath(deep)


def test_rejects_dotdot_traversal(tree):
    _, root = tree
    with pytest.raises(lfb.PathOutsideRootError):
        lfb.ensure_within(root, os.path.join(root, "..", "outside"))


def test_rejects_absolute_escape(tree):
    tmp, root = tree
    with pytest.raises(lfb.PathOutsideRootError):
        lfb.ensure_within(root, str(tmp / "outside"))


def test_rejects_sibling_prefix(tree):
    """/x/data-evil must not pass as inside /x/data (the startswith bug)."""
    tmp, root = tree
    with pytest.raises(lfb.PathOutsideRootError):
        lfb.ensure_within(root, str(tmp / "data-evil"))


def test_rejects_symlink_escape(tree):
    tmp, root = tree
    link = os.path.join(root, "sneaky")
    os.symlink(str(tmp / "outside"), link)
    with pytest.raises(lfb.PathOutsideRootError):
        lfb.ensure_within(root, link)


# ── breadcrumbs_for ──


def test_free_nav_breadcrumbs_show_full_machine_path():
    crumbs = lfb.breadcrumbs_for("/Users/example/Desktop", "/Users/example/Desktop/projects", True)
    assert [c["name"] for c in crumbs] == ["/", "Users", "example", "Desktop", "projects"]
    assert crumbs[0]["path"] == "/"
    assert crumbs[-1]["path"] == "/Users/example/Desktop/projects"
    assert crumbs[3]["path"] == "/Users/example/Desktop"


def test_confined_breadcrumbs_hide_container_prefix():
    crumbs = lfb.breadcrumbs_for(
        lfb.DOCKER_MOUNT, os.path.join(lfb.DOCKER_MOUNT, "a", "b"),
        False, host_root_label="Desktop",
    )
    assert [c["name"] for c in crumbs] == ["Desktop", "a", "b"]
    assert crumbs[0]["path"] == lfb.DOCKER_MOUNT
    assert crumbs[-1]["path"] == os.path.join(lfb.DOCKER_MOUNT, "a", "b")


def test_confined_breadcrumbs_at_root_is_single_segment():
    crumbs = lfb.breadcrumbs_for(lfb.DOCKER_MOUNT, lfb.DOCKER_MOUNT, False,
                                 host_root_label="Datasets")
    assert crumbs == [{"name": "Datasets", "path": lfb.DOCKER_MOUNT}]


# ── list_subfolders ──


def test_listing_sorted_hidden_skipped_counts(tmp_path):
    (tmp_path / "Beta" / "inner").mkdir(parents=True)
    (tmp_path / "Beta" / "one.txt").write_text("x")
    (tmp_path / "Beta" / "two.txt").write_text("x")
    (tmp_path / "Beta" / ".hidden.txt").write_text("x")
    (tmp_path / "alpha").mkdir()
    (tmp_path / ".git").mkdir()
    (tmp_path / "loose-file.txt").write_text("x")

    folders = lfb.list_subfolders(str(tmp_path))

    assert [f["name"] for f in folders] == ["alpha", "Beta"]  # case-insensitive sort
    beta = folders[1]
    assert beta["path"] == str(tmp_path / "Beta")
    assert beta["file_count"] == 2  # hidden file not counted
    assert beta["folder_count"] == 1


def test_listing_unreadable_current_raises(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("chmod 000 is not enforced for root")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            lfb.list_subfolders(str(locked))
    finally:
        locked.chmod(0o755)

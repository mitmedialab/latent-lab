"""Pure filesystem-browsing logic for live-folder datasets.

Kept free of FastAPI / database imports so the containment and
breadcrumb rules are unit-testable without app_server/main.py's heavy
dependency graph (same convention as the other contract tests in
/tests). main.py owns HTTP status codes and the SystemSettings lookup;
this module owns path semantics.

Two browse modes exist:

- Docker: the host DATASETS_PATH is bind-mounted read-only at
  /app/datasets. Browsing is confined to the mount and the root is not
  editable at runtime.
- Native (Electron): the server reads the local filesystem directly.
  The starting folder is the SystemSettings override falling back to
  the DATASETS_PATH env var, and the user may navigate anywhere their
  OS user can read.
"""

import os

DOCKER_MOUNT = "/app/datasets"


class PathOutsideRootError(Exception):
    """Candidate path escapes the confined browse root."""


def resolve_root(datasets_path_env: str | None, override: str | None,
                 docker_mount_exists: bool) -> tuple[str, bool] | None:
    """Resolve (root, editable) for the browse session.

    Returns None when the feature is unconfigured (DATASETS_PATH unset)
    — the caller turns that into a 404 so the upload page hides the tab.
    """
    if not datasets_path_env:
        return None
    if docker_mount_exists:
        return DOCKER_MOUNT, False
    root = override or datasets_path_env
    return os.path.realpath(os.path.expandvars(os.path.expanduser(root))), True


def ensure_within(root: str, candidate: str) -> str:
    """Resolve candidate and reject it unless it is root or inside root.

    realpath + commonpath so neither `..` segments, absolute paths, nor
    symlinks can escape, and a sibling like /data/foobar can't pass as
    inside /data/foo.
    """
    resolved = os.path.realpath(candidate)
    try:
        contained = os.path.commonpath([root, resolved]) == root
    except ValueError:
        contained = False
    if not contained:
        raise PathOutsideRootError(candidate)
    return resolved


def breadcrumbs_for(root: str, current: str, free_nav: bool,
                    host_root_label: str = "Datasets") -> list:
    """Path-bar segments for the folder picker.

    Native mode shows the full absolute path so the user sees where they
    are on their machine; Docker mode shows the mount as a single fixed
    root segment (container paths would only mislead) plus any subpath.
    """
    crumbs = []
    if free_nav:
        crumbs.append({"name": "/", "path": os.sep})
        acc = os.sep
        for part in [p for p in current.split(os.sep) if p]:
            acc = os.path.join(acc, part)
            crumbs.append({"name": part, "path": acc})
    else:
        crumbs.append({"name": host_root_label, "path": root})
        rel = os.path.relpath(current, root)
        if rel != ".":
            acc = root
            for part in rel.split(os.sep):
                acc = os.path.join(acc, part)
                crumbs.append({"name": part, "path": acc})
    return crumbs


def list_subfolders(current: str) -> list:
    """Immediate visible subdirectories of `current`, sorted by name.

    Unreadable children (e.g. macOS TCC-protected dirs) are skipped
    rather than failing the whole listing; a fully unreadable `current`
    propagates PermissionError to the caller.
    """
    folders = []
    with os.scandir(current) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if not entry.is_dir(follow_symlinks=True):
                    continue
                file_count = 0
                folder_count = 0
                with os.scandir(entry.path) as children:
                    for child in children:
                        if child.name.startswith("."):
                            continue
                        if child.is_file(follow_symlinks=False):
                            file_count += 1
                        elif child.is_dir(follow_symlinks=False):
                            folder_count += 1
            except PermissionError:
                continue
            folders.append({
                "name": entry.name,
                "path": entry.path,
                "file_count": file_count,
                "folder_count": folder_count,
            })
    folders.sort(key=lambda f: f["name"].lower())
    return folders

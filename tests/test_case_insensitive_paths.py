"""Tracked paths must survive a case-insensitive checkout (macOS, Windows).

Two tracked names that differ only in case cannot coexist on the default
macOS filesystem — and, the subtler failure this test exists for, two
MODULES whose names differ only in case cannot be told apart by an
extension-less import there. ``client/src/components/Settings/`` once held
``DatasetDetails.tsx`` (the component) beside ``datasetDetails.ts`` (its
pure builder): webpack tries ``.tsx`` before ``.ts``, so the component's
``import … from './datasetDetails'`` resolved to ITSELF on a Mac, while
TypeScript tries ``.ts`` first and sent ``index.tsx``'s
``'./DatasetDetails'`` to the builder. Linux CI built it fine; every Mac
failed ``next build`` ("multiple modules with names that only differ in
casing", then a typed-lint parse error on the component), which is what
broke the local filescape DMG build.

Rule: within one directory, no two tracked entries may have stems (a
directory's name, or a file's name without its last extension) that are
equal ignoring case but differ exactly.
"""
from __future__ import annotations

import os
import subprocess
from collections import defaultdict

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def case_collisions(paths):
    """Return ``[(directory, sorted stems)]`` for every case-only clash.

    ``paths`` are repository-relative and ``/``-separated. Every path
    component is checked: a directory under its whole name, a file under
    its name without the last extension.
    """
    spellings = defaultdict(set)
    for path in paths:
        parts = path.split("/")
        for depth, name in enumerate(parts, start=1):
            parent = "/".join(parts[: depth - 1])
            stem = name if depth < len(parts) else os.path.splitext(name)[0]
            spellings[(parent, stem.lower())].add(stem)
    return sorted(
        (parent or ".", sorted(stems))
        for (parent, _), stems in spellings.items()
        if len(stems) > 1
    )


def test_detects_the_shapes_that_break_a_mac_checkout():
    assert case_collisions(["a/Foo.tsx", "a/foo.ts"]) == [("a", ["Foo", "foo"])]
    assert case_collisions(["a/Foo/index.ts", "a/foo.ts"]) == [("a", ["Foo", "foo"])]
    assert case_collisions(["README.md", "readme.md"]) == [(".", ["README", "readme"])]
    # The same stem in the same case is no case problem (foo.ts + foo.tsx),
    # a different stem is no clash (foo.ts + foo.test.ts), and the same
    # name in another directory is fine.
    assert case_collisions(["a/foo.ts", "a/foo.tsx", "a/foo.test.ts", "b/Foo.ts"]) == []


def _tracked_paths():
    try:
        out = subprocess.run(
            ["git", "-C", REPO_ROOT, "ls-files", "-z"],
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"not a git checkout or git unavailable: {exc}")
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def test_no_tracked_names_differ_only_in_case():
    paths = _tracked_paths()
    assert len(paths) > 100, "git ls-files returned suspiciously few paths"
    clashes = case_collisions(paths)
    assert clashes == [], (
        "These tracked names differ only in case and break case-insensitive "
        "checkouts (macOS); rename one of each pair: "
        + "; ".join(f"{d}: {', '.join(stems)}" for d, stems in clashes)
    )

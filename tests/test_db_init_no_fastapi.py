"""db-init CLI scripts must not need fastapi.

The db-init image (sql/Dockerfile) installs no web framework, but
``make user`` / ``make tenant`` / ``make encryption rotate`` run
``sql/scripts/*.py`` inside it. ``make user promote cloud=1`` crashed in
production with ``ModuleNotFoundError: No module named 'fastapi'``
because shared/auth/roles.py imported fastapi at module scope.

Two guards:
  * runtime — load roles.py with fastapi made unimportable and use the
    names manage_users.py needs;
  * static — walk every ``shared.*`` module the db-init scripts import
    (transitively) and fail if any imports fastapi/starlette at module
    scope. Needs no third-party packages, so it runs everywhere.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Scripts the Makefile runs via `$COMPOSE run --rm db-init python scripts/...`.
DB_INIT_SCRIPTS = (
    "manage_users.py",
    "manage_tenants.py",
    "rotate_encryption.py",
    "manage_db.py",
)
WEB_FRAMEWORKS = ("fastapi", "starlette")


def test_roles_importable_without_fastapi(monkeypatch):
    # A None entry in sys.modules makes `import fastapi` raise ImportError.
    for name in WEB_FRAMEWORKS:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setitem(sys.modules, "shared", sys.modules.get("shared") or types.ModuleType("shared"))
    monkeypatch.setitem(
        sys.modules, "shared.auth", sys.modules.get("shared.auth") or types.ModuleType("shared.auth")
    )

    spec = importlib.util.spec_from_file_location(
        "_roles_no_fastapi", os.path.join(REPO_ROOT, "shared", "auth", "roles.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # What manage_users.py uses.
    assert mod.ROLE_ADMIN == "admin"
    assert mod.ROLE_USER == "user"
    # The rest of the fastapi-free surface stays usable too.
    admin = types.SimpleNamespace(id=1, role=mod.ROLE_ADMIN)
    assert mod.is_admin(admin) is True
    assert mod.effective_public(True, admin) is True


# ---------------------------------------------------------------------------
# Static closure check
# ---------------------------------------------------------------------------


def _module_path(modname: str) -> str | None:
    """Repo file for a ``shared.*`` module name, or None if not in-repo."""
    base = os.path.join(REPO_ROOT, *modname.split("."))
    for cand in (base + ".py", os.path.join(base, "__init__.py")):
        if os.path.isfile(cand):
            return cand
    return None


def _imports(path: str, modname: str | None, top_level_only: bool):
    """Yield absolute module names imported by ``path``.

    ``top_level_only`` restricts to module-scope imports (excluding
    ``if TYPE_CHECKING:`` blocks) — what runs when the module is imported.
    Scripts are scanned fully because their function-local imports are
    exactly what the CLI subcommands execute.
    """
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    is_pkg = path.endswith("__init__.py")
    package = (modname if is_pkg else modname.rpartition(".")[0]) if modname else ""

    def visit(nodes):
        for node in nodes:
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
                continue
            if isinstance(node, ast.Import):
                for a in node.names:
                    yield a.name
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parts = package.split(".")
                    parts = parts[: len(parts) - (node.level - 1)]
                    base = ".".join(parts + ([node.module] if node.module else []))
                else:
                    base = node.module or ""
                yield base
                for a in node.names:
                    yield f"{base}.{a.name}"  # may be a submodule
            if top_level_only:
                if isinstance(node, (ast.If, ast.Try, ast.With)):
                    for field in ("body", "orelse", "finalbody", "handlers"):
                        sub = getattr(node, field, [])
                        for s in sub:
                            yield from visit(getattr(s, "body", None) or [s])
            else:
                yield from visit(
                    [c for c in ast.iter_child_nodes(node) if isinstance(c, ast.stmt)]
                )

    yield from visit(tree.body)


def _parents(modname: str):
    parts = modname.split(".")
    for i in range(1, len(parts)):
        yield ".".join(parts[:i])


@pytest.mark.parametrize("script", DB_INIT_SCRIPTS)
def test_db_init_script_shared_closure_has_no_fastapi(script):
    script_path = os.path.join(REPO_ROOT, "sql", "scripts", script)
    queue = [m for m in _imports(script_path, None, top_level_only=False) if m.startswith("shared")]
    seen: set[str] = set()
    offenders = []
    while queue:
        mod = queue.pop()
        # Importing a.b.c executes a/__init__ and a/b/__init__ first.
        for name in [*_parents(mod), mod]:
            if name in seen or not name.startswith("shared"):
                continue
            seen.add(name)
            path = _module_path(name)
            if path is None:
                continue
            for imp in _imports(path, name, top_level_only=True):
                if imp.split(".")[0] in WEB_FRAMEWORKS:
                    offenders.append(f"{os.path.relpath(path, REPO_ROOT)} imports {imp}")
                elif imp.startswith("shared"):
                    queue.append(imp)
    assert not offenders, (
        f"sql/scripts/{script} runs in the db-init image (no fastapi), but its "
        f"shared.* imports pull in a web framework at module scope:\n  "
        + "\n  ".join(sorted(set(offenders)))
    )

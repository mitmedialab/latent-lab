"""Deployment-entrypoint coverage — the class of failure the redesign
suite structurally could not catch.

Post-mortem context: `make run cloud` failed at db-init with Postgres
25001 even though 145 tests were green, because (a) no test executed
`sql/scripts/manage_db.py` — the command every db-init/db-migrate
container actually runs (the migration staircase test drives alembic
directly, and its fixture creates databases with its own admin engine),
(b) no test exercised the PRODUCTION connector's engine shape
(creator= + pool_pre_ping + session guards) on the AUTOCOMMIT path that
CREATE/DROP DATABASE requires, and (c) the sql image installed UNPINNED
dependencies, so a routine rebuild resolved SQLAlchemy 2.x and armed the
latent bug. Unchanged code + unexecuted path + floating versions =
invisible to a change-driven test suite.

This suite closes each leg:
- the exact container invocations (`manage_db.py init/migrate/...`) run
  as subprocesses through the production connector, in BOTH the repo
  layout and a staged container layout (/app-shaped),
- the connector regression: raw-autocommit statements work on a pooled,
  pre-ping'd, session-guarded engine that has already served traffic,
- static guards: every compose `command:` script exists, every compose
  Dockerfile exists, and the sql image's dependency list stays pinned.

Requires TEST_DATABASE_URL (pgvector Postgres with CREATE DATABASE).
"""

import os
import re
import shutil
import subprocess
import sys

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO)

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

SCRATCH_DB = "latentlab_entrypoint_test"


def _db_env():
    from urllib.parse import urlparse

    parsed = urlparse((TEST_DB_URL or "").replace("postgresql+pg8000", "postgresql"))
    return {
        **os.environ,
        "DB_LOCAL": "true",
        "DB_HOST": parsed.hostname or "localhost",
        "DB_PORT": str(parsed.port or 5432),
        "DB_USER": parsed.username or "postgres",
        "DB_PASSWORD": parsed.password or "",
        "DB_NAME": SCRATCH_DB,
        "PYTHONPATH": REPO,
    }


def _drop_scratch():
    import sqlalchemy as sa

    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(
            sa.text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{SCRATCH_DB}' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))
    admin.dispose()


@pytest.fixture()
def scratch_db():
    _drop_scratch()
    yield
    _drop_scratch()


def _manage_db(script_path: str, command: str, timeout: int = 300):
    return subprocess.run(
        [sys.executable, script_path, command],
        env=_db_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _assert_schema_present():
    import sqlalchemy as sa

    base, _, _db = (TEST_DB_URL or "").rpartition("/")
    eng = sa.create_engine(f"{base}/{SCRATCH_DB}")
    with eng.connect() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public'"
                )
            )
        }
    eng.dispose()
    # Legacy + v2 through the FULL chain (P1 substrate, P3 projections,
    # P5 topics).
    for expected in ("dataset", "object", "item", "job", "projection", "topic_set"):
        assert expected in tables, f"missing {expected} after migrate"


def _assert_custom_init_landed():
    """custom_init.sql's extensions must exist IN THE TARGET DATABASE.

    Pins two silent failure modes of run_custom_sql: (a) SQLAlchemy 2.x
    ignores the removed execution_options(autocommit=True), so the old
    code's statements were rolled back on close; (b) the connector's
    cached engine pointed at the admin 'postgres' database (built while
    wait_for_database_server had DB_NAME overridden), so even committed
    statements landed in the wrong database."""
    import sqlalchemy as sa

    base, _, _db = (TEST_DB_URL or "").rpartition("/")
    eng = sa.create_engine(f"{base}/{SCRATCH_DB}")
    with eng.connect() as conn:
        available = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT name FROM pg_available_extensions "
                    "WHERE name IN ('uuid-ossp','pg_trgm')"
                )
            )
        }
        installed = {
            r[0] for r in conn.execute(sa.text("SELECT extname FROM pg_extension"))
        }
    eng.dispose()
    assert available, "test Postgres lacks contrib extensions entirely"
    missing = available - installed
    assert not missing, (
        f"custom_init.sql extensions {sorted(missing)} not installed in the "
        "TARGET database — statements were rolled back or ran against the "
        "admin database"
    )


@needs_pg
def test_manage_db_container_matrix_repo_layout(scratch_db):
    """The EXACT commands the db-init / db-migrate containers run, in the
    exact order compose runs them — plus idempotent re-init and the reset
    path (which exercises DROP DATABASE)."""
    script = os.path.join(REPO, "sql", "scripts", "manage_db.py")
    for command in ("init", "init", "migrate", "reset-migrate"):
        result = _manage_db(script, command)
        assert result.returncode == 0, (
            f"manage_db.py {command} failed:\n{result.stdout[-2000:]}"
            f"\n{result.stderr[-2000:]}"
        )
    _assert_schema_present()
    _assert_custom_init_landed()


@needs_pg
def test_manage_db_container_matrix_image_layout(scratch_db, tmp_path):
    """Same matrix from a staged /app-shaped directory (scripts/,
    migrations/, alembic.ini at the root — the layout sql/Dockerfile
    creates), so path-resolution assumptions the containers depend on
    (`_sql_root`, alembic script_location) are covered, not assumed."""
    app = tmp_path / "app"
    shutil.copytree(os.path.join(REPO, "sql", "scripts"), app / "scripts")
    shutil.copytree(os.path.join(REPO, "sql", "migrations"), app / "migrations")
    shutil.copy(os.path.join(REPO, "sql", "alembic.ini"), app / "alembic.ini")

    for command in ("init", "migrate"):
        result = subprocess.run(
            [sys.executable, str(app / "scripts" / "manage_db.py"), command],
            env=_db_env(),
            cwd=str(app),
            capture_output=True,
            text=True,
            timeout=300,
        )
        assert result.returncode == 0, (
            f"[image layout] manage_db.py {command} failed:\n"
            f"{result.stdout[-2000:]}\n{result.stderr[-2000:]}"
        )
    _assert_schema_present()


@needs_pg
def test_custom_init_failures_are_nonfatal(scratch_db, tmp_path):
    """A failing custom_init.sql statement must NOT fail db-init: the file
    is an optional hook (stock content = convenience extensions nothing
    depends on), and managed Postgres can refuse CREATE EXTENSION by
    privilege — that must not block the whole deployment from booting
    (db-migrate and both servers gate on db-init succeeding)."""
    app = tmp_path / "app"
    shutil.copytree(os.path.join(REPO, "sql", "scripts"), app / "scripts")
    shutil.copytree(os.path.join(REPO, "sql", "migrations"), app / "migrations")
    shutil.copy(os.path.join(REPO, "sql", "alembic.ini"), app / "alembic.ini")
    (app / "scripts" / "custom_init.sql").write_text(
        "CREATE EXTENSION IF NOT EXISTS \"definitely_not_a_real_extension\";\n"
        "SELECT 1;\n"
    )

    result = subprocess.run(
        [sys.executable, str(app / "scripts" / "manage_db.py"), "init"],
        env=_db_env(),
        cwd=str(app),
        capture_output=True,
        text=True,
        timeout=300,
    )
    combined = result.stdout + result.stderr
    assert result.returncode == 0, (
        f"init must survive a failing custom statement:\n{combined[-2000:]}"
    )
    assert "non-fatal" in combined, "the failed statement must be logged loudly"


@needs_pg
def test_connector_autocommit_survives_pooled_preping_traffic(scratch_db):
    """The exact mechanism that broke db-init, pinned at the connector
    level: on the PRODUCTION connector's engine (creator= + pool_pre_ping
    + session guards) that has already served ordinary traffic — so the
    pool holds used, pre-ping'd connections — a transaction-forbidden
    statement must still succeed through the raw-autocommit path, and the
    session guards must actually be applied without leaving the fresh
    connection inside an open transaction."""
    import sqlalchemy as sa

    from shared.database.connector import PostgreSQLConnector

    env = _db_env()
    old = {k: os.environ.get(k) for k in
           ("DB_LOCAL", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME")}
    os.environ.update({k: env[k] for k in old})
    os.environ["DB_NAME"] = "postgres"
    try:
        connector = PostgreSQLConnector()
        engine = connector.connect()

        # Ordinary traffic first: pool now holds used connections, and any
        # later checkout goes through pre-ping.
        with engine.connect() as conn:
            # Session guards applied (statement_timeout SET stuck)…
            timeout = conn.execute(sa.text("SHOW statement_timeout")).scalar()
            assert timeout not in (None, "0", "0ms")
            # …and the guard left no open transaction behind on the raw
            # connection (a NULL backend xid = nothing in progress).
            conn.rollback()
            xid = conn.exec_driver_sql(
                "SELECT pg_current_xact_id_if_assigned()"
            ).scalar()
            assert xid is None

        # The db-init regression: CREATE/DROP DATABASE through the same
        # pooled engine (this is what failed with 25001 under SQLAlchemy
        # 2.x before the raw-autocommit fix).
        sys.path.insert(0, os.path.join(REPO, "sql", "scripts"))
        from manage_db import DatabaseManager

        DatabaseManager._execute_autocommit(
            engine, f'CREATE DATABASE "{SCRATCH_DB}"'
        )
        DatabaseManager._execute_autocommit(
            engine, f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'
        )
        connector.close()
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_compose_commands_and_dockerfiles_exist():
    """Every compose service command that invokes a python script must
    reference a file that exists in its build context, and every
    referenced Dockerfile must exist — entrypoint drift fails HERE, not
    at deploy time."""
    import yaml

    compose_files = [
        f for f in os.listdir(REPO)
        if f.startswith("docker-compose") and f.endswith(".yaml")
    ]
    assert compose_files
    checked_scripts = 0
    for fname in compose_files:
        with open(os.path.join(REPO, fname)) as f:
            doc = yaml.safe_load(f) or {}
        for name, svc in (doc.get("services") or {}).items():
            build = svc.get("build")
            if isinstance(build, dict) and build.get("dockerfile"):
                context = build.get("context", ".")
                dockerfile = os.path.normpath(
                    os.path.join(REPO, context, build["dockerfile"])
                )
                assert os.path.isfile(dockerfile), (
                    f"{fname}:{name}: missing {build['dockerfile']}"
                )
            command = svc.get("command")
            if isinstance(command, list) and "python" in command[:1] + command[1:2]:
                for part in command:
                    if part.endswith(".py"):
                        # Container layout: sql scripts live at
                        # /app/scripts; server images run from their own
                        # source dirs. Resolve against the known roots.
                        candidates = [
                            os.path.join(REPO, part),
                            os.path.join(REPO, "sql", part),
                            os.path.join(REPO, "app_server", part),
                            os.path.join(REPO, "processing_server", part),
                        ]
                        assert any(os.path.isfile(c) for c in candidates), (
                            f"{fname}:{name}: command references {part}, "
                            "which exists in no known build context"
                        )
                        checked_scripts += 1
    assert checked_scripts >= 2  # at least the db-init/db-migrate pair


def test_sql_image_dependencies_are_pinned():
    """The sql image's floating installs are what turned a routine rebuild
    into a production outage. Every package in its install line must carry
    an exact '==' pin."""
    with open(os.path.join(REPO, "sql", "Dockerfile")) as f:
        src = f.read()
    installs = re.findall(
        r"uv pip install\s+((?:[^\\\n]|\\\n)+)", src
    )
    assert installs
    for block in installs:
        packages = [
            p for p in re.split(r"[\s\\]+", block)
            if p and not p.startswith("-") and p != "install"
        ]
        for pkg in packages:
            if pkg.startswith("/") or pkg.startswith("."):
                continue  # local editable paths (-e /shared)
            assert "==" in pkg, (
                f"sql/Dockerfile installs unpinned package {pkg!r} — pin it "
                "(unpinned installs broke db-init when a rebuild resolved "
                "SQLAlchemy 2.x)"
            )

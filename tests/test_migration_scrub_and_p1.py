"""Migration verification: a9b0c1d2e3f4 (secret scrub) + b0c1d2e3f4a5 (P1).

Runs the real alembic chain twice against a scratch database created for
the test: first to just before the scrub revision, seeds a dataset row with
plaintext secrets the way the old code did, then upgrades to head and
asserts the data effect (secrets nulled), the schema effect (api_key
nullable, 13 v2 tables, vector extension), and downgrade safety.

Requires TEST_DATABASE_URL (pgvector Postgres, superuser-ish: CREATE
DATABASE). Skipped otherwise.
"""

import os
import subprocess
import sys

import pytest

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

SCRATCH_DB = "latentlab_migration_scrub_test"
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _admin_engine():
    import sqlalchemy as sa

    return sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")


def _scratch_url():
    base, _, _dbname = TEST_DB_URL.rpartition("/")
    return f"{base}/{SCRATCH_DB}"


def _alembic(env_overrides, *args):
    env = {
        **os.environ,
        "DB_LOCAL": "true",
        "DB_NAME": SCRATCH_DB,
        **env_overrides,
        "PYTHONPATH": REPO,
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=os.path.join(REPO, "sql"),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


@pytest.fixture(scope="module")
def scratch_db():
    import sqlalchemy as sa

    from urllib.parse import urlparse

    parsed = urlparse(TEST_DB_URL.replace("postgresql+pg8000", "postgresql"))
    env = {
        "DB_HOST": parsed.hostname or "localhost",
        "DB_PORT": str(parsed.port or 5432),
        "DB_USER": parsed.username or "postgres",
        "DB_PASSWORD": parsed.password or "",
    }
    def _drop(conn):
        # Lingering pool connections (e.g. from an earlier aborted run in the
        # same process) block DROP DATABASE — terminate them first.
        conn.execute(
            sa.text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE datname = '{SCRATCH_DB}' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}"'))

    admin = _admin_engine()
    with admin.connect() as conn:
        _drop(conn)
        conn.execute(sa.text(f'CREATE DATABASE "{SCRATCH_DB}"'))
    admin.dispose()
    yield env
    admin = _admin_engine()
    with admin.connect() as conn:
        _drop(conn)
    admin.dispose()


def test_scrub_migration_data_and_schema_effects(scratch_db):
    import sqlalchemy as sa

    # 1. Chain up to just BEFORE the scrub revision.
    res = _alembic(scratch_db, "upgrade", "e1f2a3b4c5d6")
    assert res.returncode == 0, res.stderr[-3000:]

    eng = sa.create_engine(_scratch_url())

    # 2. Seed a dataset row exactly the way the removed code did: plaintext
    #    deployment key + legacy password. api_key was NOT NULL back then.
    with eng.begin() as conn:
        nullable = conn.execute(
            sa.text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name='dataset' AND column_name='api_key'"
            )
        ).scalar_one()
        assert nullable == "NO"  # pre-scrub schema really was NOT NULL
        conn.execute(
            sa.text(
                "INSERT INTO dataset (name, slug, description, owner_id, "
                "owner_email, api_key, password, public, data_type, status, "
                "created_at) VALUES ('d', 'd', 'd', '1', 'a@b.c', "
                "'sk-plaintext-leak', 'hunter2', false, 'csv', 'complete', now())"
            )
        )

    # 3. Upgrade to head (scrub + P1 foundations).
    res = _alembic(scratch_db, "upgrade", "head")
    assert res.returncode == 0, res.stderr[-3000:]

    with eng.begin() as conn:
        api_key, password = conn.execute(
            sa.text("SELECT api_key, password FROM dataset WHERE slug='d'")
        ).one()
        assert api_key is None and password is None  # secrets scrubbed

        nullable = conn.execute(
            sa.text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name='dataset' AND column_name='api_key'"
            )
        ).scalar_one()
        assert nullable == "YES"

        ext = conn.execute(
            sa.text("SELECT count(*) FROM pg_extension WHERE extname='vector'")
        ).scalar_one()
        assert ext == 1

        v2_tables = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public'"
                )
            )
        }
        expected = {
            "source", "item", "item_version", "chunk_set", "chunk",
            "metadata_field", "embedding_space", "chunk_embedding",
            "item_embedding", "space_alignment", "job", "dataset_event",
            "dataset_event_seq",
        }
        missing = expected - v2_tables
        assert not missing, f"missing v2 tables: {missing}"

        # chunk.content_hash landed with its index.
        cols = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name='chunk'"
                )
            )
        }
        assert "content_hash" in cols

    # 4. Downgrading below the redesign migrations removes every v2 table
    #    and nothing else (target the revision — "-1" would drift every time
    #    a new phase migration extends the chain).
    res = _alembic(scratch_db, "downgrade", "a9b0c1d2e3f4")
    assert res.returncode == 0, res.stderr[-3000:]
    with eng.begin() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public'"
                )
            )
        }
        assert "item" not in tables and "job" not in tables
        assert "dataset" in tables  # legacy schema untouched
        row = conn.execute(sa.text("SELECT api_key FROM dataset WHERE slug='d'")).one()
        assert row[0] is None  # scrub is deliberately irreversible

    # 5. Re-upgrade is clean (idempotent-by-revision).
    res = _alembic(scratch_db, "upgrade", "head")
    assert res.returncode == 0, res.stderr[-3000:]
    eng.dispose()


def test_p3_projection_tables_created_by_their_own_migration(scratch_db):
    """Regression: the P1 migration must create ONLY its 13 tables — a bare
    create_all would create later-phase tables early and collide with their
    own migrations (caught live when c1d2e3f4a5b6 landed)."""
    import sqlalchemy as sa

    # The module-scoped scratch DB may sit at head after the scrub test —
    # rewind below the redesign migrations for a clean staircase.
    res = _alembic(scratch_db, "downgrade", "a9b0c1d2e3f4")
    assert res.returncode == 0, res.stderr[-3000:]
    res = _alembic(scratch_db, "upgrade", "b0c1d2e3f4a5")
    assert res.returncode == 0, res.stderr[-3000:]
    eng = sa.create_engine(_scratch_url())
    with eng.begin() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public'"
                )
            )
        }
        assert "projection" not in tables and "projection_point" not in tables

    res = _alembic(scratch_db, "upgrade", "head")
    assert res.returncode == 0, res.stderr[-3000:]
    with eng.begin() as conn:
        tables = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema='public'"
                )
            )
        }
        assert "projection" in tables and "projection_point" in tables
    eng.dispose()

"""Data-migration test for
c9d0e1f2a3b4_reset_stream_order_for_topic_first_ordering.

Follows the pattern in tests/test_user_role_migration.py for data-only
migrations: re-emit the migration's upgrade SQL directly against an
in-memory SQLite engine, rather than invoking Alembic's runtime. No DDL
differs pre/post this migration, so we build the schema from the real ORM
metadata instead of hand-constructing a table.
"""

import pytest

from tests.conftest import evict_pathless_shared_stubs


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    # Earlier test modules stub shared.* into sys.modules (see e.g.
    # test_agentic_ui_actions / test_api_key_helpers) and can leave
    # path-less stubs behind. These tests import the real package at
    # test time, so evict any stale stubs first.
    evict_pathless_shared_stubs()



@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_with_stream_order(session, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i),
                y=float(-i),
                title=f"t{i}",
                object_id=i + 1,
                dataset_id=1,
                reducer_id=1,
                stream_order=i + 1,
            )
        )
    session.commit()


def _apply_upgrade(session):
    """Re-emit the migration's upgrade SQL directly."""
    from sqlalchemy import text

    session.execute(text("UPDATE reduced_object SET stream_order = NULL"))
    session.commit()


def test_resets_all_stream_orders_to_null(session):
    from shared.database.database import ReducedObject

    _seed_with_stream_order(session, n=5)
    _apply_upgrade(session)

    rows = session.query(ReducedObject.stream_order).all()
    assert all(r[0] is None for r in rows)


def test_is_safe_to_run_twice(session):
    from shared.database.database import ReducedObject

    _seed_with_stream_order(session, n=3)
    _apply_upgrade(session)
    _apply_upgrade(session)  # second run must not error

    rows = session.query(ReducedObject.stream_order).all()
    assert all(r[0] is None for r in rows)

"""build_overview must return the first min(1000, total) [id, x, y] triples in
stream_order, consistent with the streaming pages."""

import types

import pytest

from tests.conftest import evict_pathless_shared_stubs


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    # Earlier test modules stub shared.* into sys.modules (see e.g.
    # test_agentic_ui_actions / test_api_key_helpers) and can leave
    # path-less stubs behind. These tests import the real package at
    # test time, so evict any stale stubs first.
    evict_pathless_shared_stubs()



def _seed(session, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i), y=float(-i), title=f"t{i}",
                object_id=i + 1, dataset_id=1, reducer_id=1,
            )
        )
    session.commit()


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_overview_is_capped_and_ordered(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=5)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    overview = dt.build_overview(session, ds, rd, limit=1000)
    assert len(overview) == 5
    assert all(len(triple) == 3 for triple in overview)
    # Ordered by stream_order → same order as the first streaming page.
    page = dt.get_stream_page(session, ds, rd, limit=1000, offset=0)
    assert [t[0] for t in overview] == [r.id for r in page]


def test_overview_respects_cap(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=12)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    overview = dt.build_overview(session, ds, rd, limit=5)
    assert len(overview) == 5

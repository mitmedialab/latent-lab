"""The sort=stream path must page reduced objects by stream_order in SQL,
returning disjoint, ordered, complete pages — without loading the whole table.
We test the query helper the endpoint delegates to (get_stream_page) directly
against in-memory SQLite.
"""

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


def test_stream_pages_are_ordered_disjoint_and_complete(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=7)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    page0 = dt.get_stream_page(session, ds, rd, limit=3, offset=0)
    page1 = dt.get_stream_page(session, ds, rd, limit=3, offset=3)
    page2 = dt.get_stream_page(session, ds, rd, limit=3, offset=6)

    orders0 = [r.stream_order for r in page0]
    orders1 = [r.stream_order for r in page1]
    orders2 = [r.stream_order for r in page2]

    assert orders0 == [1, 2, 3]
    assert orders1 == [4, 5, 6]
    assert orders2 == [7]
    seen = {r.id for r in page0 + page1 + page2}
    assert len(seen) == 7  # disjoint + complete

"""Minimal SQLAlchemy type for pgvector's ``vector`` column.

Deliberately dependency-free (the ``pgvector`` PyPI package would add a
lock-file change to both servers for what is, until the retrieval phase,
just DDL + list-in/list-out IO over pg8000's text protocol). The wire
format is pgvector's canonical ``[1.0,2.0,...]`` string. Phase 3 may swap
this for ``pgvector.sqlalchemy.Vector`` when ANN query ergonomics matter;
the column type on disk is identical either way.
"""

from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType):
    cache_ok = True

    def __init__(self, dims: int | None = None):
        self.dims = dims

    def get_col_spec(self, **kw) -> str:
        # Dimensionless columns are valid in pgvector and let one table
        # hold spaces of different dims; ANN indexes are created later,
        # per space, over a fixed-dims cast expression.
        return f"vector({self.dims})" if self.dims else "vector"

    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            return "[" + ",".join(repr(float(v)) for v in value) + "]"

        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None:
                return None
            if isinstance(value, (list, tuple)):
                return [float(v) for v in value]
            text = value.strip()
            if text.startswith("["):
                text = text[1:-1]
            if not text:
                return []
            return [float(v) for v in text.split(",")]

        return process

from sqlalchemy.orm import Session
from sqlalchemy import func

from .database import Reducer, reducer_association_table
from .base_table import BaseTable


class ReducerTable(BaseTable):
    def __init__(self):
        super().__init__(Reducer)

    def get_reducer_by_dataset_ids(self, db: Session, dataset_ids: list):
        return (
            db.query(Reducer)
            .join(reducer_association_table)
            .filter(reducer_association_table.c.dataset_id.in_(dataset_ids))
            .group_by(Reducer.id)
            .having(func.count() == len(dataset_ids))
            .first()
        )

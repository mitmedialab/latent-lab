from sqlalchemy.orm import Session

from .database import ReducedObject
from .base_table import BaseTable


class ReducedObjectTable(BaseTable):
    def __init__(self):
        super().__init__(ReducedObject)

    def get_all_records_by_dataset_and_reducer(self, db: Session, dataset, reducer):
        return (
            db.query(ReducedObject)
            .filter(ReducedObject.dataset == dataset)
            .filter(ReducedObject.reducer == reducer)
            .all()
        )

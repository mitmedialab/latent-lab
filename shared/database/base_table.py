from sqlalchemy.orm import Session

class BaseTable:
    def __init__(self, table_class):
        self.table_class = table_class

    def create_record(self, db: Session, **kwargs):
        new_record = self.table_class(**kwargs)
        db.add(new_record)
        return new_record

    def get_record_by_id(self, db: Session, id):
        return (
            db.query(self.table_class)
              .filter(self.table_class.id == id)
              .first()
        )

    def get_all_records(self, db: Session):
        return db.query(self.table_class).all()

    def update_record(self, db: Session, record, **kwargs):
        for key, value in kwargs.items():
            setattr(record, key, value)

    def delete_record(self, db: Session, record):
        db.delete(record)

    def delete_all_records(self, db: Session):
        db.query(self.table_class).delete()

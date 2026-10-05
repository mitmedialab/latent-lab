from sqlalchemy import or_
from sqlalchemy.orm import Session

from .database import Object
from .base_table import BaseTable


class ObjectTable(BaseTable):
    def __init__(self):
        super().__init__(Object)

    def get_objects_by_dataset(self, db: Session, dataset):
        return db.query(Object).filter(Object.dataset == dataset).all()

    def get_ids_by_keyword(self, db: Session, dataset_id: int, query: str, limit: int = 5000):
        pattern = f"%{query}%"
        rows = (
            db.query(Object.id)
            .filter(Object.dataset_id == dataset_id)
            .filter(or_(Object.title.ilike(pattern), Object.text.ilike(pattern)))
            .limit(limit)
            .all()
        )
        return [row[0] for row in rows]

    def get_object_by_id_short(self, db: Session, id: int):
        return (
            db.query(Object)
            .filter(Object.id == id)
            .with_entities(
                Object.id,
                Object.title,
                Object.text,
                Object.link,
                Object.image,
                Object.group,
                Object.dataset_id,
                Object.cluster_topic,
                Object.kmeans_cluster,
            )
            .first()
        )

    def get_text_by_ids(self, db: Session, ids: list):
        return (
            db.query(Object)
            .filter(Object.id.in_(ids))
            .with_entities(Object.id, Object.text)
            .all()
        )

    def get_embeddings_by_ids(self, db: Session, ids: list):
        return (
            db.query(Object)
            .filter(Object.id.in_(ids))
            .with_entities(Object.id, Object.embedding)
            .all()
        )

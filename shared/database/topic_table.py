from sqlalchemy.orm import Session

from .database import Topic, Object, topic_association_table
from .base_table import BaseTable


class TopicTable(BaseTable):
    def __init__(self):
        super().__init__(Topic)

    def create_or_update_topic(self, db: Session, dataset, object, existing_topics, text: str):
        existing_topic = next((t for t in existing_topics if t.text == text), None)

        if existing_topic is None:
            return self.create_record(db, dataset=dataset, text=text, objects=[object])
        else:
            existing_topic.objects.append(object)
            return existing_topic

    def get_topics_by_dataset(self, db: Session, dataset):
        return (
            db.query(Topic)
            .filter(Topic.dataset == dataset)
            .order_by(Topic.id)
            .all()
        )

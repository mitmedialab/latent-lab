from sqlalchemy.orm import Session

from .database import ReducedTopic
from .base_table import BaseTable


class ReducedTopicTable(BaseTable):
    def __init__(self):
        super().__init__(ReducedTopic)

    def create_reduced_topics(self, db: Session, dataset, reducer, topics, reduced_objects):
        sorted_topics = sorted(topics, key=lambda t: len(t.objects), reverse=True)
        reduced_topics = []

        for i, topic in enumerate(sorted_topics):
            objects = topic.objects

            x = y = 0
            start = end = None

            topic_reduced_objects = [
                ro for ro in reduced_objects if ro.object in objects
            ]

            for ro in topic_reduced_objects:
                obj = ro.object
                if obj.date is not None:
                    start = obj.date if start is None else min(start, obj.date)
                    end = obj.date if end is None else max(end, obj.date)
                x += ro.x
                y += ro.y

            x /= len(objects)
            y /= len(objects)

            reduced_topic = ReducedTopic(
                dataset=dataset,
                reducer=reducer,
                x=x,
                y=y,
                text=topic.text,
                ranking=i,
                topic=topic,
                start=start,
                end=end,
            )
            reduced_topics.append(reduced_topic)

        return reduced_topics

from tqdm import tqdm
import pandas as pd
import pickle

from shared.database import (
    ReducedObject,
    ReducedTopic,
    ReducerTable,
    chunk_and_commit,
)
from shared.storage import upload_pickle, get_file


def create_reducer(
    session,
    datasets,
    objects,
):
    df = pd.DataFrame.from_dict({object: object.embedding for object in objects}).T
    keys = list(df.index)
    import umap
    reducer_model = umap.UMAP(random_state=42)
    points = reducer_model.fit_transform(df)
    object_to_point = {keys[i]: points[i].tolist() for i in range(len(keys))}

    reducer_table = ReducerTable()
    reducer = reducer_table.create_record(
        session,
        datasets=datasets,
    )
    session.commit()

    upload_pickle(reducer_model, "reducers/reducer_" + str(reducer.id) + ".pkl")

    return reducer, object_to_point


def load_from_reducer(dataset, reducer):
    reducer_model = pickle.loads(get_file(f"reducers/reducer_{reducer.id}.pkl"))

    df = pd.DataFrame.from_dict(
        {object: object.embedding for object in dataset.objects}
    ).T
    keys = list(df.index)
    points = reducer_model.transform(df)
    object_to_point = {keys[i]: points[i].tolist() for i in range(len(keys))}

    return object_to_point


def process_reduced_objects(session, dataset, reducer, object_to_point):
    all_reduced_objects = []
    object_to_reduced_object = {}
    for object, point in tqdm(object_to_point.items()):
        reduced_object = ReducedObject(
            reducer=reducer,
            object=object,
            x=point[0],
            y=point[1],
            title=object.title,
            group=object.group,
            date=object.date,
            dataset=dataset,
        )
        all_reduced_objects.append(reduced_object)
        object_to_reduced_object[object] = reduced_object

    chunk_and_commit(session, all_reduced_objects)
    return all_reduced_objects, object_to_reduced_object


def process_reduced_topics(
    session, dataset, reducer, all_topics, topic_to_objects, object_to_reduced_object
):
    all_reduced_topics = []
    all_topics_sorted = sorted(
        all_topics, key=lambda topic: len(topic_to_objects[topic]), reverse=True
    )
    for ranking, topic in tqdm(enumerate(all_topics_sorted)):
        topic_objects = topic_to_objects[topic]
        x, y = 0, 0
        start = None
        end = None

        for object in topic_objects:
            reduced_object = object_to_reduced_object[object]

            if reduced_object.date is not None:
                start = (
                    reduced_object.date
                    if start is None
                    else min(start, reduced_object.date)
                )
                end = (
                    reduced_object.date
                    if end is None
                    else max(end, reduced_object.date)
                )
            x += reduced_object.x
            y += reduced_object.y

        x /= len(topic_objects)
        y /= len(topic_objects)
        reduced_topic = ReducedTopic(
            dataset=dataset,
            reducer=reducer,
            x=x,
            y=y,
            text=topic.text,
            ranking=ranking,
            topic=topic,
            start=start,
            end=end,
        )
        all_reduced_topics.append(reduced_topic)

    chunk_and_commit(session, all_reduced_topics)

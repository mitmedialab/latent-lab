import os
import pickle
import json
import umap
import sys
from pathlib import Path
import pandas as pd
import numpy as np
from utils.database import (
    get_object_embedding_matrix,
    get_objects_as_dataframe,
    get_topics_as_dataframe,
)
from shared.storage.operations import upload_pickle, get_file
from shared.utils.logging import get_logger

# Initialize logger
logger = get_logger()


def create_reducer(dataset_id):
    # float32 matrix streamed from the DB: a DataFrame of Python-float lists
    # (plus its float64 flattening) peaked past 15 GB at ~110k x 1536 dims.
    keys, _sisters, matrix = get_object_embedding_matrix(dataset_id)
    if not keys:
        raise ValueError(f"No valid embeddings found for dataset {dataset_id}")

    reducer_model = umap.UMAP(metric="cosine", random_state=42)
    points = reducer_model.fit_transform(matrix)
    del matrix
    object_id_to_point = {keys[i]: points[i].tolist() for i in range(len(keys))}
    return reducer_model, object_id_to_point


def create_topic_id_to_point(dataset_id, reducer_model):
    # Bottom-up topics only: top-down topics are anchored at their members'
    # 2D centroid by rebuild_topdown_reduced_topics / step 11, not by
    # transforming the label embedding through UMAP.
    df = get_topics_as_dataframe(dataset_id, exclude_top_down=True)

    # Check if the DataFrame is empty
    if df.empty:
        logger.warning(f"No topics with embeddings found for dataset {dataset_id}. Cannot create reduced topic points.")
        return {} # Return empty dict if no topics found

    keys = list(df.index)
    df_flattened = pd.DataFrame(df["embedding"].to_list(), index=df.index)
    
    # Add a check before transforming just in case df_flattened becomes empty unexpectedly
    if df_flattened.empty:
        logger.warning(f"Flattened topic embedding DataFrame is empty for dataset {dataset_id}. Cannot create reduced topic points.")
        return {}
        
    points = reducer_model.transform(df_flattened)
    topic_id_to_point = {keys[i]: points[i].tolist() for i in range(len(keys))}
    return topic_id_to_point


def save_reducer(reducer_model, reducer_id):
    upload_pickle(reducer_model, "reducers/reducer_" + str(reducer_id) + ".pkl")


def load_reducer(reducer_id):
    """Load a persisted UMAP model from storage."""
    try:
        reducer_bytes = get_file(f"reducers/reducer_{reducer_id}.pkl")
        if reducer_bytes:
            return pickle.loads(reducer_bytes)
        return None
    except Exception as e:
        logger.error(f"Failed to load reducer {reducer_id}: {e}")
        return None


def transform_new_objects(reducer_model, dataset_id, existing_object_ids=None):
    """Use existing UMAP to .transform() only new objects.

    Returns a dict of {object_id: [x, y]} for newly transformed points.
    """
    df = get_objects_as_dataframe(dataset_id)
    if df.empty:
        return {}

    if existing_object_ids:
        df = df[~df.index.isin(existing_object_ids)]
    if df.empty:
        return {}

    # Same embedding prep as create_reducer()
    df = df.dropna(subset=["embedding"])
    df["embedding"] = df["embedding"].apply(
        lambda x: json.loads(x) if isinstance(x, str) else x
    )
    df = df[df["embedding"].apply(
        lambda x: isinstance(x, list) and len(x) > 0 and all(isinstance(v, (int, float)) for v in x)
    )]
    if df.empty:
        return {}

    keys = list(df.index)
    df_flattened = pd.DataFrame(df["embedding"].to_list(), index=df.index)
    points = reducer_model.transform(df_flattened)
    return {keys[i]: points[i].tolist() for i in range(len(keys))}

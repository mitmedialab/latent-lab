import json
import os
import sys
import asyncio
from pathlib import Path
import time
import logging
from tqdm import tqdm
import csv

from shared.ai_client import process_api_requests_from_file, get_embedding_response, get_embedding_model
from shared.ai_client.settings import get_embedding_provider

from .general import clear_file, append_to_jsonl, delete_file
from shared.utils.logging import get_logger

# Initialize logger
logger = get_logger()


def create_topic_embedding_requests_file(
    topic_text_to_object_identifiers, topic_embedding_requests_file
):
    logger.debug("create_topic_embedding_requests_file")
    logger.debug(topic_embedding_requests_file)
    logger.debug(topic_text_to_object_identifiers)
    for topic_text in topic_text_to_object_identifiers.keys():
        logger.debug(f"topic_text: {topic_text}")
        request_object = {
            "model": get_embedding_model(),
            "input": topic_text,
            "metadata": {
                "topic_text": topic_text,
            },
        }
        append_to_jsonl(json.dumps(request_object), topic_embedding_requests_file)


def create_topic_text_to_embedding(topic_embedding_responses_file):
    embedding_dict = {}

    with open(topic_embedding_responses_file) as file:
        line = file.__iter__()
        file_not_finished = True

        use_ollama = get_embedding_provider() == "ollama"

        while file_not_finished:
            try:
                embedding_json = json.loads(next(line))
                # logger.debug("embedding_json: ", embedding_json)
                # embedding_response = embedding_json[1]["data"][0]["embedding"]
                # topic_text = embedding_json[2]["topic_text"]
                if use_ollama:
                    embedding_response = embedding_json[1]
                    topic_text = embedding_json[2]["topic_text"]
                else:
                    logger.debug(f"Storing embeddings for topic: {embedding_json[2]['topic_text']}")
                    # embedding_response = embedding_json[1]["data"][0]["embedding"]
                    embedding_response = embedding_json[1]
                    topic_text = embedding_json[2]["topic_text"]

                # Guard: a bulk request that exhausted its retries (e.g. a
                # Cohere 429) is written out with its error *string* in the
                # result slot. Never store a non-numeric / empty value as a
                # topic embedding — it would later crash the UMAP reducer's
                # `float()` conversion (reducer.py:create_topic_id_to_point).
                # Skip it; the topic simply won't get a reduced point. Mirrors
                # the object-embedding guard in embeddings.py.
                if (
                    not isinstance(embedding_response, list)
                    or len(embedding_response) == 0
                    or not all(isinstance(v, (int, float)) for v in embedding_response)
                ):
                    logger.warning(
                        f"Skipping invalid topic embedding for {topic_text!r}: "
                        f"non-numeric or empty response (likely a failed/rate-limited "
                        f"embedding request)"
                    )
                    continue

                embedding_dict[topic_text] = embedding_response

            except StopIteration:
                file_not_finished = False

    return embedding_dict


async def process_topic_embedding_requests(
    topic_text_to_object_identifiers,
    topic_embedding_requests_file,
    topic_embedding_responses_file,
    rate_limit_multiplier=0.75,
    logging_level=20,
):
    # Check if there are any topics to process
    if not topic_text_to_object_identifiers:
        # Use logger for consistency with existing logging in this file
        logger.info(
            "No topic texts found in 'topic_text_to_object_identifiers'. "
            "Skipping topic embedding generation."
        )
        # Ensure the response file is cleared/exists as an empty file for downstream consumers
        clear_file(topic_embedding_responses_file)
        # No request file is created, processed, or deleted in this case.
        return

    create_topic_embedding_requests_file(
        topic_text_to_object_identifiers=topic_text_to_object_identifiers,
        topic_embedding_requests_file=topic_embedding_requests_file,
    )
    clear_file(topic_embedding_responses_file)
    
    # Configuration is now automatically retrieved from the AI provider
    await process_api_requests_from_file(
        requests_filepath=topic_embedding_requests_file,
        save_filepath=topic_embedding_responses_file,
    )
    
    delete_file(topic_embedding_requests_file)

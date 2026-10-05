import json
import os
import sys
from pathlib import Path
import re
import time
import asyncio
import logging
from tqdm import tqdm
import ast

from sklearn.feature_extraction.text import TfidfVectorizer
import numpy as np

from shared.ai_client import process_api_requests_from_file, get_chat_completion_response, get_chat_model
from shared.ai_client.settings import get_chat_provider

import base64

def content_to_base64img(blob):
    """Convert blob content to base64 image string."""
    if isinstance(blob, bytes):
        content = blob
    else:
        content = blob.download_as_bytes()
    return base64.b64encode(content).decode("utf-8")

from shared.storage import get_file

from .general import clear_file, append_to_jsonl, delete_file

from urllib.parse import urlparse

from shared.utils.logging import get_logger

# Initialize logger
logger = get_logger()


def jsonify_topics(topics_string):
    # Handle non-string input (e.g. error list from failed API requests)
    if not isinstance(topics_string, str):
        logger.warning(f"jsonify_topics received non-string input: {type(topics_string).__name__}")
        return json.dumps({"topics": []})
    # Convert to lowercase and remove special characters
    topics_list = [
        re.sub(r"[^a-zA-Z0-9\s]", "", topic.strip().lower())
        for topic in topics_string.split(",")
    ]
    return json.dumps({"topics": topics_list})


def preprocess_text(text):
    # Remove excessive repetitions of the same character
    text = re.sub(r"(.)\1{4,}", r"\1", text)

    # Remove excessive repetitions of words (e.g., "1111 1111 1111")
    text = re.sub(r"\b(\w+)\b(?:\s+\1\b){4,}", r"\1", text)

    return text


def create_topic_requests_file(
    converted_data_file, topic_requests_file, item_type, new_files_with_identifiers=None
):
    clear_file(topic_requests_file)

    logger.info(f"new_files_with_identifiers check 3 in create_topic_requests: {new_files_with_identifiers}")

    with open(converted_data_file) as file:
        line = file.__iter__()
        file_not_finished = True

        while file_not_finished:
            try:
                item = json.loads(next(line))
                logger.info(f"item type: {item_type}, item group: {item['group']}")
                logger.info(f"new_files_with_identifiers: {new_files_with_identifiers}")
                logger.info(f"item link: {item['link']}")
                item_link = urlparse(item["link"]).path
                logger.info(f"item_link: {item_link}")
                if (
                    new_files_with_identifiers
                    and item_link in new_files_with_identifiers
                ):
                    id = new_files_with_identifiers[item_link]
                    logger.info(f"in create_topic_requests_file id: {id}, item link: {item['link']}")
                else:
                    id = item["identifier"]

                is_image = (
                    get_chat_provider() == "ollama"
                    and item.get("group")
                    and item["group"].startswith("image")
                )
                llava_model = os.getenv("LLAVA_TOPIC_MODEL")
                item_text = item.get("text", "")
                has_text = bool(item_text and str(item_text).strip())

                # Use vision model for images only when LLAVA_TOPIC_MODEL is configured
                if is_image and llava_model:
                    logger.info("in topics.py ollama image case (vision model)")
                    system_message = "Give me just 3 words to describe this image. Don't say anything except the 3 words separated with commas."

                    image_link = item["link"]

                    # Handle both local file paths (file://) and cloud storage URLs
                    # Same pattern as thumbnail generation
                    if image_link.startswith("file://"):
                        # Local file system path - read directly from filesystem
                        local_path = image_link[7:]  # Remove 'file://' prefix
                        logger.debug(f"Reading local image file for topics: {local_path}")

                        if not os.path.isfile(local_path):
                            logger.error(f"Local image file not found: {local_path}")
                            continue

                        with open(local_path, "rb") as f:
                            image_temp = f.read()
                    else:
                        # Cloud storage URL - fetch from MinIO/GCS
                        parsed_url = urlparse(image_link)
                        image_path = parsed_url.path
                        logger.debug(f"Fetching image from storage for topics: {image_path}")
                        image_temp = get_file(image_path)

                        if image_temp is None:
                            logger.error(f"Failed to fetch image from storage: {image_path}")
                            continue

                    images = [content_to_base64img(image_temp)]

                    request_object = {
                        "model": llava_model,
                        "prompt": system_message,
                        "images": images,
                        "temperature": 0,
                        "metadata": {
                            "id": id,
                        },
                    }
                elif has_text:
                    # Text-based topic extraction (text items, or images with text when no vision model)
                    if is_image and not llava_model:
                        logger.info(f"No LLAVA_TOPIC_MODEL configured, using text-based topics for image id={id}")

                    system_message = f"You are a system designed to identify the top 3 topics of a {item_type}. You will be provided with the {item_type}, and you must respond with ONLY exactly 3 topics as a comma-separated list. For example, the output MUST be: topic1, topic2, topic3. The topics should be lowercase, without ANY special characters or punctuation. They should be high level and very concise regardless of the {item_type} length. Do not use abbreviations for the topics. If there is any error or you are unable to identify the topics, please respond with an empty list: ''. Do not respond with an empty list unless you absolutely cannot identify the topics. Adhere strictly to the formatting requirements. Remember that the output format MUST be: topic1, topic2, topic3."

                    text = preprocess_text(str(item_text)[0:300])
                    request_object = {
                        "model": get_chat_model(),
                        "messages": [
                            {"role": "system", "content": system_message},
                            {"role": "user", "content": text},
                        ],
                        "temperature": 0,
                        "metadata": {
                            "id": id,
                        },
                    }
                else:
                    # No vision model and no text — skip topic extraction
                    logger.warning(f"Skipping topic extraction for id={id}: no text and no vision model")
                    continue

                append_to_jsonl(json.dumps(request_object), topic_requests_file)

            except StopIteration:
                file_not_finished = False


def create_topic_text_to_object_identifiers(topic_responses_file):
    topic_text_to_object_identifiers = {}

    with open(topic_responses_file) as file:
        line = file.__iter__()
        file_not_finished = True

        while file_not_finished:
            try:
                topic_json = json.loads(next(line))

                if get_chat_provider() == "ollama":
                    # Ollama model case
                    if isinstance(topic_json, list) and len(topic_json) > 2:
                        topic_response = topic_json[
                            1
                        ]  # Accessing the ollama model response
                        logger.debug(f"topic_response in create_topic_text_to_object_identifiers: {topic_response}")
                        # Convert the comma-separated response to JSON format
                        topic_response = jsonify_topics(topic_response)
                        logger.debug(f"topic_response after jsonify_topics: {topic_response}")

                    else:
                        logger.warning("Topic JSON found without topics")
                        # logger.debug(topic_json)
                        topic_response = "{'topics': []}"
                else:
                    # Cloud API case (OpenAI, Azure OpenAI)
                    # logger.debug("topic_json: ", topic_json[1])
                    # if "choices" in topic_json[1]:
                        # topic_response = topic_json[1]["choices"][0]["message"]["content"]  # Accessing the OpenAI API response
                    if topic_json[1]:
                        topic_response = topic_json[1]  # Accessing the cloud API response
                        logger.debug(f"in create_topic_text_to_object_identifiers 1: {topic_response}")
                        # todo HERE NEED TO JASONIFY?? TODO
                        topic_response = jsonify_topics(topic_response)
                        logger.debug(f"in create_topic_text_to_object_identifiers 2: {topic_response}")

                    else:
                        logger.warning("Topic JSON found without topics")
                        # logger.debug(topic_json)
                        topic_response = "{'topics': []}"

                id = topic_json[2]["id"]
                topics = []

                try:
                    topics = ast.literal_eval(topic_response)["topics"]
                    topics = [
                        t for t in topics
                        if t.strip() and t not in ["topic1", "topic2", "topic3"]
                    ]
                except Exception as e:
                    logger.error(f"Failed to eval topic response: {topic_response}, Error: {e}")
                    continue

                for topic in topics:
                    if topic not in topic_text_to_object_identifiers:
                        topic_text_to_object_identifiers[topic] = [str(id)]
                    elif str(id) not in topic_text_to_object_identifiers[topic]:
                        topic_text_to_object_identifiers[topic].append(str(id))

            except StopIteration:
                file_not_finished = False
            except Exception as e:
                logger.error(f"Unexpected error: {e}")

    logger.debug(f"in create function topic_text_to_object_identifiers: {topic_text_to_object_identifiers}")
    return topic_text_to_object_identifiers


async def process_topics_requests(
    converted_data_file,
    topic_requests_file,
    topic_responses_file, 
    item_type,
    new_files_with_identifiers=None,
    rate_limit_multiplier=0.75,
    logging_level=20,
):
    logger.info(f"STARTING CHAT/TOPIC PROCESSING via BULK PROCESSOR for {item_type}")

    # Pre-flight: check if the AI provider is reachable before doing any work
    from shared.ai_client.factory import get_chat_client
    chat_provider = get_chat_client()
    if hasattr(chat_provider, 'check_health') and not chat_provider.check_health():
        provider_name = getattr(chat_provider, 'provider_name', 'unknown')
        raise ConnectionError(
            f"AI provider '{provider_name}' is not reachable. "
            f"Cannot extract topics. Please ensure the service is running."
        )

    logger.debug(f"new_files_with_identifiers check 2 in process_topics_requests: {new_files_with_identifiers}")
    create_topic_requests_file(
        converted_data_file=converted_data_file,
        topic_requests_file=topic_requests_file,
        item_type=item_type,
        new_files_with_identifiers=new_files_with_identifiers,
    )
    # if not new_files_with_identifiers:
    clear_file(topic_responses_file)
    logger.info(f"CALLING BULK PROCESSOR for CHAT requests - File: {topic_requests_file}")
    
    # Configuration is now automatically retrieved from the AI provider
    await process_api_requests_from_file(
        requests_filepath=topic_requests_file,
        save_filepath=topic_responses_file,
    )
    
    logger.info(f"COMPLETED CHAT/TOPIC PROCESSING via BULK PROCESSOR for {item_type}")
    delete_file(topic_requests_file)

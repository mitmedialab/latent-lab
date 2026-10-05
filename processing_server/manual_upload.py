import sys
from pathlib import Path
import asyncio
import os
import bs4
from datetime import datetime
from dotenv import load_dotenv
import pandas
from io import StringIO

import csv

# Increase the maximum size of CSV fields
csv.field_size_limit(sys.maxsize)

load_dotenv()

from utils.general import get_csv_as_json, get_json
from utils.data import create_converted_data, tokenize_divide_text, infer_column_types, jsonl_to_df
from utils.embeddings import (
    process_embeddings_requests,
    create_object_identifier_to_embedding,
)
from utils.topics import (
    process_topics_requests,
    create_topic_text_to_object_identifiers,
)
from utils.topic_embedding import (
    process_topic_embedding_requestss,
    create_topic_text_to_embedding,
)
from utils.database import (
    add_dataset_to_database,
    add_objects_to_database,
    add_topics_to_database,
    add_topic_associations_to_database,
    add_reduced_objects_to_database,
    add_reduced_topics_to_database,
    remove_entire_dataset_from_database,
    add_reducer_to_database,
)
from utils.reducer import create_reducer, save_reducer, create_topic_id_to_point
from shared.utils.logging import get_logger

# Get logger instance
logger = get_logger()

async def main():
    # remove_entire_dataset_from_database(214)
    # return

    csv_data = get_csv_as_json("tmp/test_data.csv")

    # Change this to reflect what you want on the front end
    dataset_description = "publication"
    dataset_id = add_dataset_to_database(
        name="Test Metadata",
        slug="test-metadata",
        description=dataset_description,
        public=False,
        data_type="csv",
    )

    ####################################################
    # Parser Helper Functions
    ####################################################
        
    import time
    def date_parser(date_string):
        from datetime import datetime
        import time
        date_formats = [
            # Date formats without time
            '%Y-%m-%d',           # e.g., '2021-03-07'
            '%m/%d/%y',           # e.g., '3/7/21'
            '%m-%d-%Y',           # e.g., '03-07-2021'
            '%Y/%m/%d',           # e.g., '2021/03/07'
            '%d-%m-%Y',           # e.g., '07-03-2021'
            '%d/%m/%Y',           # e.g., '07/03/2021'
            '%B %d, %Y',          # e.g., 'March 7, 2021'
            '%b %d, %Y',          # e.g., 'Mar 7, 2021'

            # Date and time formats
            '%Y-%m-%d %H:%M',     # e.g., '2021-03-07 14:30'
            '%Y-%m-%d %H:%M:%S',  # e.g., '2021-03-07 14:30:00'
            '%m/%d/%y %H:%M',     # e.g., '3/7/21 14:30'
            '%m/%d/%y %H:%M:%S',  # e.g., '3/7/21 14:30:00'
            '%m-%d-%Y %H:%M',     # e.g., '03-07-2021 14:30'
            '%m-%d-%Y %H:%M:%S',  # e.g., '03-07-2021 14:30:00'
            '%Y/%m/%d %H:%M',     # e.g., '2021/03/07 14:30'
            '%Y/%m/%d %H:%M:%S',  # e.g., '2021/03/07 14:30:00'
            '%d-%m-%Y %H:%M',     # e.g., '07-03-2021 14:30'
            '%d-%m-%Y %H:%M:%S',  # e.g., '07-03-2021 14:30:00'
            '%d/%m/%Y %H:%M',     # e.g., '07/03/2021 14:30'
            '%d/%m/%Y %H:%M:%S',  # e.g., '07/03/2021 14:30:00'
            '%B %d, %Y %H:%M',    # e.g., 'March 7, 2021 14:30'
            '%B %d, %Y %H:%M:%S', # e.g., 'March 7, 2021 14:30:00'
            '%b %d, %Y %H:%M',    # e.g., 'Mar 7, 2021 14:30'
            '%b %d, %Y %H:%M:%S', # e.g., 'Mar 7, 2021 14:30:00'

            # Formats with AM/PM
            '%Y-%m-%d %I:%M %p',     # e.g., '2021-03-07 02:30 PM'
            '%Y-%m-%d %I:%M:%S %p',  # e.g., '2021-03-07 02:30:00 PM'
            '%m/%d/%y %I:%M %p',     # e.g., '3/7/21 2:30 PM'
            '%m/%d/%y %I:%M:%S %p',  # e.g., '3/7/21 2:30:00 PM'
            '%B %d, %Y %I:%M %p',    # e.g., 'March 7, 2021 2:30 PM'
            '%b %d, %Y %I:%M:%S %p', # e.g., 'Mar 7, 2021 2:30:00 PM'
        ]
        for fmt in date_formats:
            try:
                parsed_date = datetime.strptime(date_string.strip(), fmt)
                logger.debug(f"Parsed date using format '{fmt}': {parsed_date}")
                return parsed_date.isoformat()
            except ValueError:
                continue
        # If none of the formats matched, return None
        time.sleep(1)
        logger.error(f"Error occurred: Could not parse date: {date_string}")
        return None

        
    def convert_ipfs_link(stored_link):
        # Check if the stored link starts with "https://cf-ipfs.com/ipfs/"
        prefix = "https://cf-ipfs.com/ipfs/"
        new_prefix = "https://ipfs.io/ipfs/"

        if stored_link != None and stored_link.startswith(prefix):
            # Replace the prefix with the new prefix
            return stored_link.replace(prefix, new_prefix)
        
        # If the stored link doesn't match the expected format, return it unchanged
        return stored_link


    ####################################################

    logger.info("Creating Converted Data...")
    create_converted_data(
        raw_data=csv_data,
        converted_data_file="tmp/converted_data.jsonl",  # Do not change this
        identifier=lambda item: item["Index"],
        text=lambda item: tokenize_divide_text(str(item["Description"])),
        title=lambda item: str(item["Title"]),
        static_fields=["Index", "Description", "Title", "Date", "link", "img_url"], # change this to be the static column names from your dataset (i.e. everything that should not be included in the metadata table)
        date=lambda item: date_parser(str(item["Date"])),
        link=None,
        image=None,
        # image=lambda item: convert_ipfs_link(item["image_uri"]),
        # group=lambda item: item["DocumentID"],
    )

    column_types = infer_column_types(jsonl_to_df("tmp/converted_data.jsonl"))


    ####################################################
    # DO NOT CHANGE ANYTHING BELOW THIS LINE
    ####################################################
    converted_data_file = "tmp/converted_data.jsonl"
    embedding_requests_file = "tmp/embedding_requests.jsonl"
    embedding_responses_file = "tmp/embedding_responses.jsonl"
    topic_requests_file = "tmp/topic_requests.jsonl"
    topic_responses_file = "tmp/topic_responses.jsonl"
    topic_embedding_requests_file = "tmp/topic_embedding_requests.jsonl"
    topic_embedding_responses_file = "tmp/topic_embedding_responses.jsonl"

    await asyncio.gather(
        process_embeddings_requests(
            converted_data_file=converted_data_file,
            embedding_requests_file=embedding_requests_file,
            embedding_responses_file=embedding_responses_file,
        ),
        process_topics_requests(
            converted_data_file=converted_data_file,
            topic_requests_file=topic_requests_file,
            topic_responses_file=topic_responses_file,
            item_type=dataset_description,
        ),
    )

    object_identifier_to_embedding = create_object_identifier_to_embedding(
        embedding_responses_file=embedding_responses_file
    )
    topic_text_to_object_identifiers = create_topic_text_to_object_identifiers(
        topic_responses_file=topic_responses_file,
    )

    await process_topic_embedding_requestss(
        topic_text_to_object_identifiers=topic_text_to_object_identifiers,
        topic_embedding_requests_file=topic_embedding_requests_file,
        topic_embedding_responses_file=topic_embedding_responses_file,
    )
    topic_text_to_embedding = create_topic_text_to_embedding(
        topic_embedding_responses_file=topic_embedding_responses_file,
    )

    add_objects_to_database(
        converted_data_file=converted_data_file,
        object_identifier_to_embedding=object_identifier_to_embedding,
        dataset_id=dataset_id, column_types=column_types
    )

    add_topics_to_database(
        topic_text_to_object_identifiers=topic_text_to_object_identifiers,
        topic_text_to_embedding=topic_text_to_embedding,
        dataset_id=dataset_id,
    )

    add_topic_associations_to_database(
        topic_text_to_object_identifiers=topic_text_to_object_identifiers,
        dataset_id=dataset_id,
    )

    logger.info("Creating Reducer...")
    reducer_model, object_id_to_point = create_reducer(dataset_id)
    logger.info("Creating Topic ID to Reduced (x,y) Point...")
    topic_id_to_point = create_topic_id_to_point(dataset_id, reducer_model)
    logger.info("Adding Reducer to Database...")
    reducer_id = add_reducer_to_database(dataset_id)
    logger.info("Saving Reducer...")
    save_reducer(reducer_model, reducer_id)

    logger.info("Adding Reduced Objects to Database...")
    add_reduced_objects_to_database(
        object_id_to_point=object_id_to_point,
        dataset_id=dataset_id,
        reducer_id=reducer_id,
    )

    logger.info("Adding Reduced Topics to Database...")
    add_reduced_topics_to_database(
        topic_id_to_point=topic_id_to_point,
        dataset_id=dataset_id,
        reducer_id=reducer_id,
    )
    
    logger.info("All files uploaded successfully") 

if __name__ == "__main__":
    asyncio.run(main())

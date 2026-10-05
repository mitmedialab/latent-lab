from dotenv import load_dotenv
import os
import pickle
import io

from minio import Minio
from ..utils.logging import get_logger

# Get logger instance
logger = get_logger()

tmp_loc = "/app/tmp"
os.makedirs(tmp_loc, exist_ok=True)  # ensure tmp folder exists

load_dotenv()

BUCKET_NAME = os.environ.get("STORAGE_BUCKET_NAME")
STORAGE_ENDPOINT = os.environ.get("STORAGE_ENDPOINT")
STORAGE_ACCESS_KEY = os.environ.get("STORAGE_ACCESS_KEY")
STORAGE_SECRET_KEY = os.environ.get("STORAGE_SECRET_KEY")


def get_file(source_file_name):
    client = create_storage_conn()
    temp_file = os.path.join(tmp_loc, source_file_name)

    client.fget_object(BUCKET_NAME, source_file_name, temp_file)

    with open(temp_file, "rb") as f:
        content = f.read()

    os.remove(temp_file)
    return content


def list_files_in_folder(folder_name):
    client = create_storage_conn()
    
    # Ensure the folder name has a trailing slash for proper prefix matching
    if not folder_name.endswith('/'):
        folder_name = folder_name + '/'
    
    # Use recursive=True to list all objects in the folder
    objects = client.list_objects(BUCKET_NAME, prefix=folder_name, recursive=True)
    
    # Filter out the directory itself and get only file paths
    files = [obj.object_name for obj in objects if obj.object_name != folder_name]
    logger.debug(f"Found files in MinIO: {files}")  # Debug print
    return files


def get_file_with_metadata(source_file_name):
    logger.debug(source_file_name)
    client = create_storage_conn()
    temp_file = os.path.join(tmp_loc, source_file_name)

    obj = client.fget_object(BUCKET_NAME, source_file_name, temp_file)
    with open(temp_file, "rb") as f:
        content = f.read()
    os.remove(temp_file)

    return {
        "name": source_file_name.split("/")[-1],
        "type": obj.content_type,
        "created": (
            obj.metadata.get("created") if obj.metadata and "created" in obj.metadata else None
        ),
        "content": content,
    }


def upload_pickle(python_object, destination_file_name):
    client = create_storage_conn()

    serialized_data = pickle.dumps(python_object)
    stream = io.BytesIO(serialized_data)

    result = client.put_object(
        BUCKET_NAME,
        destination_file_name,
        stream,
        length=len(serialized_data),
        content_type="application/octet-stream",
    )
    return result.etag


def upload_csv(csv_string, destination_file_name):
    client = create_storage_conn()

    if isinstance(csv_string, str):
        value = csv_string.encode("utf-8")
    else:
        value = csv_string  # assume already bytes

    stream = io.BytesIO(value)

    result = client.put_object(
        BUCKET_NAME,
        destination_file_name,
        stream,
        length=len(value),
        content_type="text/csv",
    )
    return result


def upload_file(file_content, destination_file_name, content_type, metadata):
    client = create_storage_conn()

    if isinstance(file_content, str):
        value = file_content.encode("utf-8")
    else:
        value = file_content  # assume already bytes

    stream = io.BytesIO(value)
    normalized_metadata = {k.lower(): v for k, v in metadata.items()} if metadata else None

    result = client.put_object(
        BUCKET_NAME,
        destination_file_name,
        stream,
        length=len(value),
        content_type=content_type,
        metadata=normalized_metadata,
    )
    return result


def create_storage_conn():
    return Minio(
        endpoint=STORAGE_ENDPOINT,
        access_key=STORAGE_ACCESS_KEY,
        secret_key=STORAGE_SECRET_KEY,
        secure=False,
    )

import os
import datetime
import pickle
import mimetypes
import logging
from typing import Optional, Dict, Any, List, Union
from google.api_core.retry import Retry
from minio.error import S3Error
import io

from .connector import get_connector, get_storage_type, get_bucket_name, get_storage_client

logger = logging.getLogger(__name__)


def delete_file(source_file_name: str) -> bool:
    """Delete a file from storage."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            client.remove_object(bucket_name, source_file_name)
            logger.info(f"Deleted object store file: {source_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete object store file {source_file_name}: {e}")
            return False
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(source_file_name)
            blob.delete()
            logger.info(f"Deleted GCP file: {source_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to delete GCP file {source_file_name}: {e}")
            return False


def list_files_in_folder(folder_name: str) -> List[str]:
    """List files in a folder."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            
            # Ensure the folder name has a trailing slash for proper prefix matching
            if not folder_name.endswith('/'):
                folder_name = folder_name + '/'
            
            # Use recursive=True to list all objects in the folder
            objects = client.list_objects(bucket_name, prefix=folder_name, recursive=True)
            
            # Filter out the directory itself and get only file paths
            files = [obj.object_name for obj in objects if obj.object_name != folder_name]
            logger.info(f"Found {len(files)} files in object store folder: {folder_name}")
            return files
        except Exception as e:
            logger.error(f"Failed to list object store files in {folder_name}: {e}")
            return []
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blobs = bucket.list_blobs(prefix=folder_name)
            files = [blob.name for blob in blobs]
            logger.info(f"Found {len(files)} files in GCP folder: {folder_name}")
            return files
        except Exception as e:
            logger.error(f"Failed to list GCP files in {folder_name}: {e}")
            return []


def get_file_with_metadata(source_file_name: str, folder_path: Optional[str] = None) -> Dict[str, Any]:
    """Get file with metadata."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            
            # Download file to memory
            response = client.get_object(bucket_name, source_file_name)
            content = response.read()
            
            # Get object metadata
            obj_stat = client.stat_object(bucket_name, source_file_name)
            
            return {
                "name": source_file_name.split("/")[-1],
                "type": obj_stat.content_type,
                "created": obj_stat.metadata.get("created") if obj_stat.metadata else None,
                "content": content,
                "size": obj_stat.size if obj_stat else None,
            }
        except Exception as e:
            logger.error(f"Failed to get object store file with metadata {source_file_name}: {e}")
            raise
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.get_blob(source_file_name)
            
            if not blob:
                raise FileNotFoundError(f"File not found: {source_file_name}")

            cleaned_name = source_file_name.split("/")[-1]

            return {
                "name": cleaned_name,
                "type": blob.content_type,
                "created": (
                    blob.metadata["created"]
                    if blob.metadata and "created" in blob.metadata
                    else None
                ),
                "content": blob,
                "size": blob.size,
            }
        except Exception as e:
            logger.error(f"Failed to get GCP file with metadata {source_file_name}: {e}")
            raise


def file_exists(source_file_name: str) -> bool:
    """Check if a file exists in storage without logging errors for missing files."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            client.stat_object(bucket_name, source_file_name)
            return True
        except S3Error as e:
            if e.code != 'NoSuchKey':
                logger.error(f"S3 error checking file existence {source_file_name}: {e}")
            return False
        except Exception as e:
            logger.error(f"Error checking object store file existence {source_file_name}: {e}")
            return False
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(source_file_name)
            return blob.exists()
        except Exception as e:
            logger.error(f"Error checking GCP file existence {source_file_name}: {e}")
            return False


def get_file_metadata_only(source_file_name: str) -> Dict[str, Any]:
    """Get file metadata without downloading bytes.

    Returns a dict with the same keys as ``get_file_with_metadata`` except
    ``content`` is omitted and ``cloud_key`` carries the full storage path so
    callers can fetch bytes lazily via :func:`get_file`. Use this when
    streaming many files to keep peak memory bounded.
    """
    storage_type = get_storage_type()

    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            obj_stat = client.stat_object(bucket_name, source_file_name)
            return {
                "name": source_file_name.split("/")[-1],
                "type": obj_stat.content_type,
                "created": obj_stat.metadata.get("created") if obj_stat.metadata else None,
                "cloud_key": source_file_name,
                "size": obj_stat.size if obj_stat else None,
            }
        except Exception as e:
            logger.error(f"Failed to stat object store file {source_file_name}: {e}")
            raise

    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.get_blob(source_file_name)

            if not blob:
                raise FileNotFoundError(f"File not found: {source_file_name}")

            cleaned_name = source_file_name.split("/")[-1]

            return {
                "name": cleaned_name,
                "type": blob.content_type,
                "created": (
                    blob.metadata["created"]
                    if blob.metadata and "created" in blob.metadata
                    else None
                ),
                "cloud_key": source_file_name,
                "size": blob.size,
            }
        except Exception as e:
            logger.error(f"Failed to stat GCP file {source_file_name}: {e}")
            raise


def get_file(source_file_name: str) -> Optional[bytes]:
    """Get file content as bytes."""
    storage_type = get_storage_type()

    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            response = client.get_object(bucket_name, source_file_name)
            return response.read()
        except S3Error as e:
            logger.error(f"S3 error getting file {source_file_name}: {e}")
            return None
        except Exception as e:
            logger.error(f"Error getting object store file {source_file_name}: {e}")
            return None
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(source_file_name)
            return blob.download_as_bytes()
        except Exception as e:
            logger.error(f"Error getting GCP file {source_file_name}: {e}")
            return None


def upload_csv(csv_string: str, destination_file_name: str) -> bool:
    """Upload CSV string to storage."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            
            if isinstance(csv_string, str):
                value = csv_string.encode("utf-8")
            else:
                value = csv_string

            stream = io.BytesIO(value)
            client.put_object(
                bucket_name,
                destination_file_name,
                stream,
                length=len(value),
                content_type="text/csv",
            )
            logger.info(f"Uploaded CSV to object store: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload CSV to object store {destination_file_name}: {e}")
            return False
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(destination_file_name)
            # Dataset CSVs are rewritten in place (Mirror enrichment, append,
            # reprocess) and read straight back. On a publicly readable
            # bucket Cloud Storage caches objects with no Cache-Control, and
            # a read right after an overwrite can return the old version.
            # no-store keeps them uncached.
            blob.cache_control = "no-store"
            blob.upload_from_string(data=csv_string, content_type="text/csv")
            logger.info(f"Uploaded CSV to GCP: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload CSV to GCP {destination_file_name}: {e}")
            return False


def upload_file(
    file_content: Union[str, bytes], 
    destination_file_name: str, 
    content_type: str, 
    metadata: Optional[Dict[str, str]] = None, 
    folder_path: Optional[str] = None
) -> bool:
    """Upload file to storage."""
    storage_type = get_storage_type()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            
            if isinstance(file_content, str):
                value = file_content.encode("utf-8")
            else:
                value = file_content

            stream = io.BytesIO(value)
            normalized_metadata = {k.lower(): v for k, v in metadata.items()} if metadata else None

            client.put_object(
                bucket_name,
                destination_file_name,
                stream,
                length=len(value),
                content_type=content_type,
                metadata=normalized_metadata,
            )
            logger.info(f"Uploaded file to object store: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload file to object store {destination_file_name}: {e}")
            return False
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(destination_file_name)
            
            # Set metadata if provided
            if metadata:
                blob.metadata = metadata

            blob.upload_from_string(data=file_content, content_type=content_type)
            logger.info(f"Uploaded file to GCP: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload file to GCP {destination_file_name}: {e}")
            return False


def upload_pickle(python_object: Any, destination_file_name: str) -> bool:
    """Upload pickled Python object to storage."""
    storage_type = get_storage_type()
    timeout = 300  # seconds
    retry = Retry()
    
    if storage_type == 'minio':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            
            serialized_data = pickle.dumps(python_object)
            stream = io.BytesIO(serialized_data)

            client.put_object(
                bucket_name,
                destination_file_name,
                stream,
                length=len(serialized_data),
                content_type="application/octet-stream",
            )
            logger.info(f"Uploaded pickle to object store: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload pickle to object store {destination_file_name}: {e}")
            return False
            
    elif storage_type == 'gcp':
        try:
            client = get_storage_client()
            bucket_name = get_bucket_name()
            bucket = client.bucket(bucket_name)
            blob = bucket.blob(destination_file_name)

            serialized_data = pickle.dumps(python_object)

            blob.upload_from_string(
                data=serialized_data,
                content_type="application/octet-stream",
                timeout=timeout,
                retry=retry,
            )
            logger.info(f"Uploaded pickle to GCP: {destination_file_name}")
            return True
        except Exception as e:
            logger.error(f"Failed to upload pickle to GCP {destination_file_name}: {e}")
            return False 


def generate_public_url(file_path: str) -> str:
    """Generate a public URL for accessing a file in storage."""
    storage_type = get_storage_type()
    bucket_name = get_bucket_name()
    
    if storage_type == 'minio':
        # Self-hosted S3 store: a plain link, readable anonymously thanks to
        # the bucket policy shared/storage/bootstrap.py applies
        storage_host = os.environ.get("STORAGE_HOST", "localhost:9000")
        ssl_mode = os.environ.get("STORAGE_SSL_MODE", "false").lower() == "true"
        protocol = "https" if ssl_mode else "http"
        
        return f"{protocol}://{storage_host}/{bucket_name}/{file_path}"
            
    elif storage_type == 'gcp':
        # GCP Cloud Storage public URL
        return f"https://storage.googleapis.com/{bucket_name}/{file_path}"
    
    else:
        raise ValueError(f"Unsupported storage type: {storage_type}") 
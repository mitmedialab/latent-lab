import os
import logging
import json
from typing import Optional, Dict, Any, Union
from dotenv import load_dotenv
from google.cloud import storage
from google.oauth2 import service_account
from ..utils.logging import get_logger

load_dotenv()

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class StorageConnector:
    """Storage connector supporting any S3-compatible store (via the MinIO SDK) and Google Cloud Storage."""
    
    def __init__(self):
        self._storage_client = None
        
    def _validate_environment_variables(self, required_vars: list) -> None:
        """Validate that all required environment variables are set."""
        missing_vars = [var for var in required_vars if not os.environ.get(var)]
        if missing_vars:
            raise ValueError(f"Missing required environment variables: {', '.join(missing_vars)}")
    
    def _get_storage_config(self) -> Dict[str, Any]:
        """Get storage configuration from environment variables."""
        storage_type = os.environ.get("OBJECT_STORAGE_TYPE", "gcp").lower()
        # ``minio`` is the historical name of the self-hosted S3 client path
        # (the SDK is still the ``minio`` package; the server behind it is
        # whatever S3-compatible store the deployment runs). ``s3`` is accepted
        # as a synonym so new deployments need not know that history.
        if storage_type == "s3":
            storage_type = "minio"
        
        return {
            'type': storage_type,
            'name': os.environ.get("STORAGE_NAME"),
            'host': os.environ.get("STORAGE_HOST"),
            'user': os.environ.get("STORAGE_USER"),
            'password': os.environ.get("STORAGE_PASSWORD"),
            'port': os.environ.get("STORAGE_PORT"),
            'ssl_mode': os.environ.get("STORAGE_SSL_MODE", "false").lower() == "true",
            'credentials_json': os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON"),
        }
    
    def get_storage_type(self) -> str:
        """Determine the storage type based on environment configuration."""
        config = self._get_storage_config()
        return config['type']
    
    def get_bucket_name(self) -> str:
        """Get the bucket/storage name for the current storage type."""
        config = self._get_storage_config()
        
        if not config['name']:
            raise ValueError("No storage name configured. Set STORAGE_NAME environment variable.")
        
        return config['name']
    
    def get_storage_client(self):
        """Get the appropriate storage client based on configuration.

        The client is built once and cached on this (singleton) connector —
        constructing a GCS/MinIO client re-parses credentials and stands up a
        new HTTP transport, so rebuilding it per file op made bulk uploads
        crawl (~1.4 files/s for 990 tiny files). A single client is
        thread-safe and auto-refreshes its token, so reuse is the intended
        pattern.
        """
        if self._storage_client is not None:
            return self._storage_client

        storage_type = self.get_storage_type()

        if storage_type == 'minio':
            self._storage_client = self._get_minio_client()
        elif storage_type == 'gcp':
            self._storage_client = self._get_gcp_client()
        else:
            raise ValueError(f"Unknown storage type: {storage_type}. Valid types: minio, gcp")

        return self._storage_client
    
    def _get_minio_client(self):
        """Create and return an S3 client (the MinIO SDK, pointed at STORAGE_HOST)."""
        config = self._get_storage_config()
        required_vars = ['STORAGE_HOST', 'STORAGE_USER', 'STORAGE_PASSWORD']
        self._validate_environment_variables(required_vars)
        
        from minio import Minio
        import urllib3
        
        http_client = urllib3.PoolManager(
            retries=urllib3.Retry(total=3, backoff_factor=0.2)
        )
        
        # Use port if specified, otherwise extract from host
        endpoint = config['host']
        if config['port']:
            endpoint = f"{config['host']}:{config['port']}"
        
        client = Minio(
            endpoint,
            access_key=config['user'],
            secret_key=config['password'],
            secure=config['ssl_mode'],
            http_client=http_client
        )
        
        logger.info(f"Created S3 client for endpoint: {endpoint}")
        return client
    
    def _get_gcp_client(self):
        """Get a Google Cloud Storage client using JSON credentials or default ADC."""
        try:
            # Try to use JSON credentials from environment variable
            credentials_json = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON")
            
            if credentials_json:
                logger.info("Using Google Cloud Storage credentials from GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable")
                try:
                    # Parse the JSON and create credentials directly from the dictionary
                    credentials_dict = json.loads(credentials_json)
                    credentials = service_account.Credentials.from_service_account_info(
                        credentials_dict,
                        scopes=['https://www.googleapis.com/auth/cloud-platform']
                    )
                    client = storage.Client(credentials=credentials)
                    logger.info("Successfully initialized Google Cloud Storage client with JSON credentials")
                    return client
                    
                except json.JSONDecodeError as e:
                    logger.error(f"Invalid JSON in GOOGLE_APPLICATION_CREDENTIALS_JSON: {e}")
                    raise ValueError(f"Invalid JSON format in GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable: {e}")
                except Exception as e:
                    logger.error(f"Failed to create Google Cloud Storage client from JSON credentials: {e}")
                    raise ValueError(f"Failed to initialize Google Cloud Storage client with JSON credentials: {e}")
            
            # Fallback to Application Default Credentials (ADC)
            logger.info("GOOGLE_APPLICATION_CREDENTIALS_JSON not found, falling back to Application Default Credentials")
            client = storage.Client()
            logger.info("Successfully initialized Google Cloud Storage client with Application Default Credentials")
            return client
            
        except Exception as err:
            logger.error(f"Failed to initialize Google Cloud Storage client: {err=}, {type(err)=}")
            raise

    def test_connection(self) -> bool:
        """Test the storage connection."""
        try:
            storage_type = self.get_storage_type()
            
            logger.info(f"Testing {storage_type} storage connection...")
            
            if storage_type == 'minio':
                client = self._get_minio_client()
                bucket_name = self.get_bucket_name()
                # Test by listing buckets
                client.list_buckets()
                logger.info(f"S3 storage test successful. Bucket: {bucket_name}")
                return True
                
            elif storage_type == 'gcp':
                client = self._get_gcp_client()
                bucket_name = self.get_bucket_name()
                bucket = client.bucket(bucket_name)
                list(bucket.list_blobs(max_results=1))
                logger.info(f"GCP storage test successful. Bucket: {bucket_name}")
                return True
            else:
                logger.error(f"Unknown storage type: {storage_type}")
                return False
                
        except Exception as e:
            logger.error(f"Storage connection test failed: {e}")
            return False


# Global connector instance
_connector_instance: Optional[StorageConnector] = None


def get_connector() -> StorageConnector:
    """Get the global storage connector instance."""
    global _connector_instance
    
    if _connector_instance is None:
        _connector_instance = StorageConnector()
    
    return _connector_instance


def get_storage_type() -> str:
    """Get the current storage type."""
    return get_connector().get_storage_type()


def get_bucket_name() -> str:
    """Get the current bucket name."""
    return get_connector().get_bucket_name()


def get_storage_client():
    """Get the current storage client."""
    return get_connector().get_storage_client()


def test_connection() -> bool:
    """Test the current storage connection."""
    return get_connector().test_connection() 
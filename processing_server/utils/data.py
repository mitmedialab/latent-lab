import json
import base64
import sys
import re
import gc
from pathlib import Path
from striprtf.striprtf import rtf_to_text

# from transformers import CLIPTokenizer, GPT2Tokenizer
import pypdfium2 as pdfium
from tqdm.std import tqdm
import chardet
import os
import mimetypes
import datetime
import threading
import time
from typing import Optional, Union

from google.cloud import storage

import pandas
from io import StringIO, BytesIO

# HTTP client for OCR parser service
import httpx

from .general import clear_file, append_to_jsonl, get_json
from .tokenizer import get_tokenizer
from .file_io import (
    MAX_FILE_BYTES_FOR_PROCESSING,
    _read_path_bytes,
    _fetch_cloud_bytes,
    _resolve_to_bytes,
    _get_item_bytes,
    get_file_bytes_from_blob,
)
from .frontmatter import frontmatter_date_string, resolve_date_keys

from shared.storage.content_links import content_link
from shared.storage.operations import (
    get_file,
    list_files_in_folder,
    get_file_with_metadata,
    get_file_metadata_only,
)
from shared.storage import get_storage_client

from sqlalchemy import Integer, Float, String, DateTime

from shared.utils.logging import get_logger
from shared.ai_client.settings import get_embedding_provider, get_embedding_model_name

# OCR Parser configuration
OCR_PARSING = os.environ.get("OCR_PARSING", "false").lower() == "true"
OCR_PARSER_URL = os.environ.get("OCR_PARSER_URL", "http://ocr-parser:8085")
OCR_TIMEOUT_STR = os.environ.get("OCR_TIMEOUT", "600")
OCR_TIMEOUT = None if OCR_TIMEOUT_STR.lower() == "none" else int(OCR_TIMEOUT_STR)  # None = no timeout

# Which MIME types the parser service accepts, and which of those THIS
# server actually sends it (PARSER_EMBEDS / PARSER_VISION_EMBEDS /
# PARSER_TEXT_FILES), live in the dependency-light parser_routing module so
# the routing is unit-testable without this module's heavy imports. Names
# are re-exported here for the many in-module references.
from .parser_routing import (  # noqa: E402
    PARSER_EMBEDS,
    PARSER_VISION_EMBEDS,
    PARSER_TEXT_FILES,
    PARSER_TEXT_TYPES,
    PARSER_SPREADSHEET_TYPES,
    PARSER_DOCUMENT_TYPES,
    PARSER_IMAGE_TYPES,
    ALL_PARSER_SUPPORTED_TYPES,
    SKIP_VISION_EMBED,
    is_parser_supported_type,
    parser_skip_reason,
)
from .step_progress import ThrottledProgress  # noqa: E402


# Extension → MIME mapping + the deployment allowlist now live in the
# shared module so the app server's folder-upload validation and this
# ingest path stay in lockstep. Re-exported here for the many in-module
# references (get_mime_type, the gdrive adapter's is_supported_extension
# import, etc.).
from shared.utils.file_types import (
    EXTENSION_TO_MIME,
    SUPPORTED_EXTENSIONS,
    is_supported_extension,
)


# Extensions for which `git blame`-based author chunking makes sense.
# Anything plausibly-text that humans edit by hand: source code,
# config, markdown, plaintext. Excludes images, PDFs, binaries — for
# those we fall through to the legacy one-item-per-file path. Kept
# narrower than SUPPORTED_EXTENSIONS deliberately; broaden if a real
# need surfaces.
_BLAME_CHUNKABLE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".rb", ".java",
    ".kt", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".php",
    ".sh", ".bash", ".zsh", ".fish", ".lua", ".pl", ".scala", ".clj",
    ".sql", ".r", ".m", ".mm", ".dart", ".ex", ".exs", ".elm",
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".vue",
    ".md", ".markdown", ".rst", ".adoc", ".txt",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".xml", ".dockerfile", ".tf", ".hcl", ".graphql", ".proto",
}


def _is_chunkable_for_blame(mime_type, filename: str) -> bool:
    """Heuristic: should the chunker bother running on this file?"""
    if mime_type and isinstance(mime_type, str) and mime_type.startswith("text/"):
        return True
    ext = os.path.splitext(filename)[1].lower()
    return ext in _BLAME_CHUNKABLE_EXTENSIONS


def _author_chunking_enabled(dataset) -> bool:
    settings = getattr(dataset, "settings", None) or {}
    return settings.get("code_chunking_method") == "author"


def _author_chunks_for(dataset, rel_path: str):
    """Run the chunker for one file. Lazy import to keep this module
    importable on non-git deployments."""
    from utils.git_chunker import author_chunks_for_file

    settings = dataset.settings or {}
    return author_chunks_for_file(
        dataset.folder_path,
        rel_path,
        min_region_lines=int(settings.get("code_chunking_min_region_lines") or 5),
        ignore_whitespace=bool(
            settings.get("code_chunking_ignore_whitespace")
            if settings.get("code_chunking_ignore_whitespace") is not None
            else True
        ),
    )


def _link_with_lines(dataset, rel_path: str, fallback_link, start: int, end: int):
    """Build a deep-link to a line range. Falls back to the file-level
    link if the source adapter doesn't support line ranges."""
    try:
        from shared.live_sources import build_adapter
        abs_path = os.path.join(dataset.folder_path, rel_path)
        adapter = build_adapter(dataset)
        lf = getattr(adapter, "link_for", None)
        if lf is None:
            return fallback_link
        # Try the line-aware signature first; fall back if the adapter
        # is older.
        try:
            return lf(abs_path, start_line=start, end_line=end) or fallback_link
        except TypeError:
            return lf(abs_path) or fallback_link
    except Exception:
        return fallback_link


root_datasets_path = os.getenv("DATASETS_PATH", "")
if root_datasets_path:
    DATASETS_PATH = os.path.expandvars(os.path.expanduser(root_datasets_path))
else:
    DATASETS_PATH = None

# Initialize logger
logger = get_logger()

logger.debug("Initializing tokenizer...")
_tokenizer = get_tokenizer()

# Resolve the embedding model's max token limit dynamically.
# This queries the provider (Ollama /api/show, or OpenAI known-model table)
# so tokenize_divide_text chunks text to fit the model's actual context window.
DEFAULT_CHUNK_TOKENS = 8191  # Safe fallback (OpenAI ada-002 limit)

# Safety margins for chunking text to fit embedding model context windows.
#
# The HuggingFace tokenizer (Python) and the provider's internal tokenizer (Go/C++ in
# Ollama's GGUF runtime) are different implementations of the same vocabulary.  For most
# text they agree, but discrepancies accumulate on long inputs — Unicode normalization,
# subword boundary decisions, and whitespace handling can each add a few tokens.  On a
# 2000-token chunk the drift can exceed 2-3%, pushing the chunk past the model's hard
# context limit.  Additionally the provider may prepend task prefixes ("search_document: ")
# and special tokens ([CLS], [SEP]) that are invisible to our tokenizer.
#
# Margins:
#   FALLBACK_SAFETY_MARGIN  — used when tokenizer is completely wrong (tiktoken for Ollama)
#   OLLAMA_HF_SAFETY_MARGIN — used when HF tokenizer matches the model family but is a
#                             different implementation than the GGUF runtime tokenizer
#   OPENAI_SPECIAL_TOKEN_RESERVE — used for OpenAI where tiktoken is the exact tokenizer
FALLBACK_SAFETY_MARGIN = 0.5       # 50% margin when using wrong tokenizer entirely
OLLAMA_HF_SAFETY_MARGIN = 0.85     # 15% margin for HF↔GGUF tokenizer implementation drift
OPENAI_SPECIAL_TOKEN_RESERVE = 48  # Fixed reserve for OpenAI (tiktoken is exact)

# Known context lengths for common embedding models.
# Used as reliable fallback when the provider API is unavailable or returns None.
KNOWN_MODEL_CONTEXT_LENGTHS = {
    "nomic-embed-text": 2048,
    "nomic-embed-text:v1.5": 2048,
    "nomic-embed-text:latest": 2048,
    "text-embedding-ada-002": 8191,
    "text-embedding-3-small": 8191,
    "text-embedding-3-large": 8191,
    "mxbai-embed-large": 512,
    "all-minilm": 256,
    "snowflake-arctic-embed": 512,
}


def _lookup_known_context_length(model: str) -> Optional[int]:
    """Look up context length from built-in dict, trying exact then prefix match."""
    if model in KNOWN_MODEL_CONTEXT_LENGTHS:
        return KNOWN_MODEL_CONTEXT_LENGTHS[model]
    # Strip tag for prefix match (e.g. "nomic-embed-text:v1.5" -> "nomic-embed-text")
    base = model.split(":")[0].lower()
    if base in KNOWN_MODEL_CONTEXT_LENGTHS:
        return KNOWN_MODEL_CONTEXT_LENGTHS[base]
    return None


def _resolve_embedding_token_limit() -> int:
    """Get the embedding model's context length from the active AI provider.

    Resolution order:
    1. Query provider API (Ollama /api/show or OpenAI known-model table)
    2. Built-in dict of known model context lengths
    3. DEFAULT_CHUNK_TOKENS fallback (8191)

    When using Ollama with a fallback tokenizer (tiktoken instead of the model's
    actual tokenizer), applies a 50% safety margin to avoid exceeding context length.
    When the correct HF tokenizer is loaded, reserves a small margin for special
    tokens that the model adds internally (e.g. [CLS], [SEP]).
    """
    model = get_embedding_model_name()
    ctx = None

    # 1. Try provider API
    if model:
        try:
            from shared.ai_client import get_embedding_client
            provider = get_embedding_client()
            ctx = provider.get_model_context_length(model)
            if ctx:
                logger.info(f"Got context length {ctx} from provider API for '{model}'")
        except Exception as e:
            logger.warning(f"Could not query provider for context length: {type(e).__name__}: {e}")

    # 2. Fallback to known model dict
    if not ctx and model:
        ctx = _lookup_known_context_length(model)
        if ctx:
            logger.info(f"Got context length {ctx} from built-in dict for '{model}'")

    # 3. Apply safety margins and return
    if ctx:
        ai_provider = get_embedding_provider()
        if ai_provider == "ollama":
            if not _tokenizer.is_exact:
                # Completely wrong tokenizer (tiktoken for Ollama model)
                safe_ctx = int(ctx * FALLBACK_SAFETY_MARGIN)
                logger.info(
                    f"Embedding model '{model}' context length: {ctx} tokens "
                    f"(using {safe_ctx} with 50% fallback safety margin — "
                    f"set EMBEDDING_TOKENIZER_MODEL for exact tokenization)"
                )
            else:
                # HF tokenizer loaded — matches model family but different
                # implementation than the GGUF runtime tokenizer in Ollama.
                # Token count drift can exceed 2-3% on long chunks, so use
                # a percentage margin rather than a fixed reserve.
                safe_ctx = int(ctx * OLLAMA_HF_SAFETY_MARGIN)
                logger.info(
                    f"Embedding model '{model}' context length: {ctx} tokens, "
                    f"chunking at {safe_ctx} (tokenizer: {_tokenizer.name}, "
                    f"15% safety margin for HF↔GGUF drift)"
                )
            return safe_ctx
        # OpenAI/Azure: tiktoken is the exact tokenizer, small fixed reserve suffices
        safe_ctx = ctx - OPENAI_SPECIAL_TOKEN_RESERVE
        logger.info(f"Embedding model '{model}' context length: {ctx} tokens, chunking at {safe_ctx} (tokenizer: {_tokenizer.name})")
        return safe_ctx

    logger.warning(f"Using default chunk token limit: {DEFAULT_CHUNK_TOKENS} — add '{model}' to KNOWN_MODEL_CONTEXT_LENGTHS if this is wrong")
    return DEFAULT_CHUNK_TOKENS

_embedding_max_tokens: Optional[int] = None

def _get_embedding_max_tokens() -> int:
    """Lazily resolve the embedding token limit on first use."""
    global _embedding_max_tokens
    if _embedding_max_tokens is None:
        _embedding_max_tokens = _resolve_embedding_token_limit()
    return _embedding_max_tokens


def get_mime_type(filename: str, detected_type: Optional[str] = None) -> Optional[str]:
    """
    Get MIME type for a file, preferring extension-based detection.
    
    Args:
        filename: Name of the file
        detected_type: MIME type detected by mimetypes module
        
    Returns:
        MIME type string or None
    """
    ext = Path(filename).suffix.lower()
    
    # First try our extension mapping
    if ext in EXTENSION_TO_MIME:
        return EXTENSION_TO_MIME[ext]
    
    # Fall back to detected type
    if detected_type:
        return detected_type
    
    # Try mimetypes module
    mime_type, _ = mimetypes.guess_type(filename)
    return mime_type


def content_to_text(blob):
    if isinstance(blob, str):
        # If it's already a string, use it directly
        content = blob
    elif isinstance(blob, bytes):
        # If it's bytes (from MinIO), decode it
        try:
            content = blob.decode("utf-8")
        except UnicodeDecodeError:
            # If UTF-8 decoding fails, try to detect the encoding
            detected = chardet.detect(blob)
            content = blob.decode(detected['encoding'] or 'utf-8', errors='replace')
    else:
        # Assume blob is a GCS Blob and try to download as string
        content = blob.download_as_string().decode("utf-8")
    return content


def jsonl_to_df(file_path):
    df = pandas.read_json(file_path, orient='records', lines=True)
    return df

def get_data_from_csv(dataset):
    csv_data = get_file("data/" + dataset.slug + "/converted_data.csv")
    csv_string = csv_data.decode("utf-8")
    df = pandas.read_csv(StringIO(csv_string))
    records = df.to_dict(orient="records")
    # Note: file_size_bytes will be calculated per-row based on text content in create_converted_data()
    return records

def infer_column_types(df):
    # infer the SQLAlchemy data types based on the pandas DataFrame column types
    column_types = {}
    
    for column in df.columns:
        dtype = df[column].dtype
    
        if pandas.api.types.is_integer_dtype(dtype):
            column_types[column] = Integer
        elif pandas.api.types.is_float_dtype(dtype):
            column_types[column] = Float
        elif pandas.api.types.is_string_dtype(dtype):
            column_types[column] = String
        elif pandas.api.types.is_datetime64_any_dtype(dtype):
            column_types[column] = DateTime
        else:
            column_types[column] = String  # Default to String if type is unknown
    
    return column_types

def tokenize_divide_text(text, num_tokens=None):
    if num_tokens is None:
        num_tokens = _get_embedding_max_tokens()
    text = str(text)
    # Tokenize the text using the correct tokenizer for the model
    tokens = _tokenizer.encode(text)
    token_list = []
    while tokens:
        this_group_tokens, tokens = tokens[:num_tokens], tokens[num_tokens:]
        token_list.append(_tokenizer.decode(this_group_tokens))
    return token_list


def pdf_content_to_text(blob):
    """Plain text of a PDF, page by page (pypdfium2). Accepts the PDF as
    bytes, a binary stream, or a GCS blob."""
    text = ""
    try:
        if isinstance(blob, storage.Blob):  # Check if the blob is a GCS blob
            data = blob.download_as_bytes()
        elif hasattr(blob, "read"):
            data = blob.read()
        else:
            data = blob  # Assume it's already the PDF's bytes

        pdf = pdfium.PdfDocument(data)
        try:
            for index in range(len(pdf)):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    # pdfium ends lines with CRLF; the pipeline expects LF.
                    text += textpage.get_text_bounded().replace("\r\n", "\n")
                    text += "\n"
                finally:
                    textpage.close()
                    page.close()
        finally:
            pdf.close()
    except Exception as e:
        text = f"Error extracting text: {str(e)}"

    return text


# =========================================================================
# PDF image splitting helpers
# =========================================================================


def parse_text_and_image_sections(text: str) -> tuple[list[str], list[str]]:
    """Parse [TEXT]/[IMAGE] delimited content into separate lists.

    The parser service emits blocks like:
        [TEXT]
        some text content
        [TEXT]

        [IMAGE]
        image caption text
        [IMAGE]

    Returns (text_sections, image_captions) preserving order within each category.
    """
    text_sections: list[str] = []
    image_captions: list[str] = []

    # Match [TEXT]...[TEXT] and [IMAGE]...[IMAGE] blocks
    text_pattern = re.compile(r'\[TEXT\]\n(.*?)\n\[TEXT\]', re.DOTALL)
    image_pattern = re.compile(r'\[IMAGE\]\n(.*?)\n\[IMAGE\]', re.DOTALL)

    for m in text_pattern.finditer(text):
        content = m.group(1).strip()
        if content:
            text_sections.append(content)

    for m in image_pattern.finditer(text):
        content = m.group(1).strip()
        if content:
            image_captions.append(content)

    return text_sections, image_captions


# Global cache for parser results and embeddings
_parser_results_cache: dict = {}
_parser_embeddings_cache: dict = {}


def get_parser_embeddings_cache() -> dict:
    """Get the cache of pre-computed embeddings from parser service."""
    return _parser_embeddings_cache


def clear_parser_cache():
    """Clear the parser results cache."""
    global _parser_results_cache, _parser_embeddings_cache
    _parser_results_cache = {}
    _parser_embeddings_cache = {}


def get_content_type_for_upload(mime_type: str) -> str:
    """Get the content type string for multipart upload."""
    return mime_type or "application/octet-stream"


PARSER_BATCH_SIZE = int(os.environ.get("PARSER_BATCH_SIZE", "10"))


def _download_parser_image(url: str, dest_dir: str, filename: str) -> Optional[str]:
    """Download an image from the parser HTTP URL and save locally.

    Returns the local file path on success, or None on failure.
    """
    try:
        resp = httpx.get(url, timeout=30)
        resp.raise_for_status()
        local_path = os.path.join(dest_dir, filename)
        with open(local_path, "wb") as f:
            f.write(resp.content)
        return os.path.abspath(local_path)
    except Exception as e:
        logger.warning(f"Failed to download parser image {url}: {e}")
        return None


def _process_parser_result(result: dict) -> tuple[str, dict]:
    """Process a single parser result dict into (filename, parsed_data). Updates caches."""
    global _parser_results_cache, _parser_embeddings_cache

    filename = result.get("filename", "")
    if result.get("success", False):
        parsed = {
            "text": result.get("text", ""),
            "chunks": result.get("chunks", []),
            "file_category": result.get("file_category", "unknown"),
            "has_images": result.get("has_images", False),
            "image_count": result.get("image_count", 0),
            "image_filenames": result.get("image_filenames", []),
        }
        _parser_results_cache[filename] = parsed

        if result.get("embedding"):
            _parser_embeddings_cache[filename] = result["embedding"]
            parsed["embedding"] = result["embedding"]

        return filename, parsed
    else:
        logger.warning(
            f"Parsing failed for {filename}: {result.get('error', 'Unknown error')}"
        )
        return filename, {"text": "", "error": result.get("error")}


# ───────────────────────── OCR_PARSER_AUTH=oidc support ──────────────────────
# When OCR_PARSER_URL points at a Cloud Run service (or any IAM-protected
# endpoint), set OCR_PARSER_AUTH=oidc and every parser request gets a
# Google OIDC ID token attached as Authorization: Bearer <token>. The
# audience is the parser's scheme+host, which Cloud Run expects.
#
# Strict opt-in: if OCR_PARSER_AUTH is unset (the default for electron,
# dev, local, and in-cluster docker-compose), _get_parser_auth_headers
# returns {} and the request goes out exactly as before. The google-auth
# import is lazy so it never runs in those deployments.
_oidc_token_cache: dict[str, tuple[str, float]] = {}
_oidc_token_lock = threading.Lock()


def _get_parser_auth_headers(endpoint: str) -> dict[str, str]:
    """Return the Authorization header for the parser, if configured."""
    if os.environ.get("OCR_PARSER_AUTH", "").lower() != "oidc":
        return {}

    from urllib.parse import urlparse
    parsed = urlparse(endpoint)
    audience = f"{parsed.scheme}://{parsed.netloc}"

    with _oidc_token_lock:
        cached = _oidc_token_cache.get(audience)
        now = time.monotonic()
        if cached and cached[1] > now:
            return {"Authorization": f"Bearer {cached[0]}"}

        # Lazy import — only loaded when this branch actually runs.
        from google.oauth2 import id_token
        from google.auth.transport import requests as gauth_requests

        token = id_token.fetch_id_token(gauth_requests.Request(), audience)
        # Google ID tokens live 1 h; refresh 10 min early.
        _oidc_token_cache[audience] = (token, now + 50 * 60)
        return {"Authorization": f"Bearer {token}"}


def _send_parser_batch(
    file_items: list[tuple[str, Union[bytes, str], str]],
    endpoint: str,
    params: dict,
    batch_label: str = "",
) -> dict[str, dict]:
    """Send a single sub-batch to the parser service and return results.
    Uses NDJSON streaming when available so per-file progress is logged.

    Each entry's source may be raw bytes OR a filesystem path. Path sources
    are read lazily here so memory peaks at one batch (PARSER_BATCH_SIZE
    files) instead of the full dataset.
    """
    # Materialize bytes for just this batch. Skip entries that fail to
    # resolve (oversized / unreadable) so the rest of the batch proceeds.
    resolved: list[tuple[str, bytes, str]] = []
    for filename, source, mime_type in file_items:
        b = _resolve_to_bytes(source)
        if b is None:
            logger.warning(f"Skipping {filename}: could not resolve bytes")
            continue
        resolved.append((filename, b, mime_type))

    if not resolved:
        return {}

    files = [
        ("files", (filename, file_bytes, get_content_type_for_upload(mime_type)))
        for filename, file_bytes, mime_type in resolved
    ]

    # Scale timeout with batch size; OCR_TIMEOUT=None means no timeout
    if OCR_TIMEOUT is None:
        batch_timeout = None  # No timeout
    else:
        per_file_timeout = OCR_TIMEOUT if OCR_TIMEOUT > 0 else 600
        batch_timeout = per_file_timeout * len(file_items)

    total = len(file_items)
    results = {}
    started = time.monotonic()

    # When the parser is hosted off-cluster behind Cloud Run IAM (or any
    # IAM-protected endpoint), attach an OIDC Bearer token. No-op for the
    # default in-cluster path; gated strictly on OCR_PARSER_AUTH=oidc.
    auth_headers = _get_parser_auth_headers(endpoint)

    # Try streaming endpoint first for per-file progress logs
    stream_endpoint = endpoint.replace("/parse-batch", "/parse-batch-stream")
    if stream_endpoint != endpoint:
        try:
            with httpx.Client(timeout=batch_timeout) as client:
                with client.stream(
                    "POST",
                    stream_endpoint,
                    files=files,
                    params=params,
                    headers=auth_headers,
                ) as response:
                    response.raise_for_status()
                    done = 0
                    for line in response.iter_lines():
                        if not line:
                            continue
                        result = json.loads(line)
                        filename, parsed = _process_parser_result(result)
                        results[filename] = parsed
                        done += 1
                        status = "ok" if "error" not in parsed else "FAILED"
                        logger.info(
                            f"  {batch_label}[{done}/{total}] {filename} — {status} "
                            f"(+{time.monotonic() - started:.1f}s)"
                        )
            return results
        except (httpx.HTTPStatusError, httpx.ConnectError) as e:
            # Streaming endpoint not available, fall back to regular batch
            logger.debug(f"Streaming endpoint unavailable ({e}), falling back to batch")
            results = {}

    # Fallback: regular (non-streaming) batch endpoint
    with httpx.Client(timeout=batch_timeout) as client:
        response = client.post(
            endpoint, files=files, params=params, headers=auth_headers
        )
        response.raise_for_status()
        data = response.json()

    for result in data.get("results", []):
        filename, parsed = _process_parser_result(result)
        results[filename] = parsed

    return results


PARSER_MAX_RETRIES = int(os.environ.get("PARSER_MAX_RETRIES", "3"))
PARSER_RETRY_DELAY = float(os.environ.get("PARSER_RETRY_DELAY", "2.0"))


def parse_files_batch(
    file_items: list[tuple[str, Union[bytes, str], str]],  # (filename, bytes_or_path, mime_type)
    generate_embeddings: bool = False,
    on_progress=None,
) -> dict[str, dict]:
    """
    Send files to parser service for batch processing.
    Large batches are split into sub-batches of PARSER_BATCH_SIZE to avoid timeouts.
    Includes retry logic for transient network errors (e.g. host.docker.internal unreachable).

    Args:
        file_items: List of (filename, source, mime_type) tuples. ``source`` may be
            raw bytes or a filesystem path string; paths are read lazily per-batch
            so peak memory is bounded by PARSER_BATCH_SIZE * PARSER_MAX_CONCURRENT_BATCHES
            instead of the full dataset.
        generate_embeddings: Whether to request embeddings from parser
        on_progress: Optional ``callback(files_done, files_total)`` invoked on
            the calling thread each time a sub-batch finishes (success or
            failure), so a long parse can report within its pipeline step.
            Exceptions it raises are logged and ignored.

    Returns:
        Dictionary mapping filename to parse result with 'text' and optionally 'embedding'
    """
    import time as _time

    if not file_items:
        return {}

    logger.info(f"Sending {len(file_items)} files to parser service at {OCR_PARSER_URL}")

    # Choose endpoint based on whether we need embeddings
    if generate_embeddings and PARSER_EMBEDS:
        endpoint = f"{OCR_PARSER_URL}/parse-and-embed"
        params = {"generate_embeddings": "true"}
    else:
        endpoint = f"{OCR_PARSER_URL}/parse-batch"
        params = {}

    # Split into sub-batches and send concurrently so that a slow file in one
    # batch doesn't block idle parser workers from picking up files from the
    # next batch.  The parser's shared ThreadPoolExecutor naturally limits the
    # actual number of parallel conversions (default 4 workers).
    from concurrent.futures import ThreadPoolExecutor as _BatchPool
    from concurrent.futures import as_completed as _batch_as_completed

    all_results = {}
    total_batches = (len(file_items) + PARSER_BATCH_SIZE - 1) // PARSER_BATCH_SIZE

    # How many batches to keep in-flight at once.  2-3 is enough to keep the
    # parser workers saturated without loading too many files into memory.
    max_concurrent = int(os.environ.get("PARSER_MAX_CONCURRENT_BATCHES", "3"))

    def _run_batch(batch, batch_num):
        """Send one batch with retry logic.  Returns dict of results."""
        batch_results = {}
        batch_label = f"Batch {batch_num}/{total_batches} "
        logger.info(f"Parser batch {batch_num}/{total_batches}: sending {len(batch)} files")
        batch_started = _time.monotonic()

        last_error = None
        for attempt in range(PARSER_MAX_RETRIES + 1):
            try:
                results = _send_parser_batch(batch, endpoint, params, batch_label=batch_label)
                batch_results.update(results)
                succeeded = sum(1 for r in results.values() if "error" not in r)
                logger.info(
                    f"Parser batch {batch_num}/{total_batches}: "
                    f"{succeeded}/{len(batch)} files succeeded "
                    f"in {_time.monotonic() - batch_started:.1f}s"
                )
                last_error = None
                break  # Success
            except httpx.TimeoutException:
                per_file_timeout = OCR_TIMEOUT if OCR_TIMEOUT and OCR_TIMEOUT > 0 else 600
                bt = per_file_timeout * len(batch)
                logger.error(
                    f"Parser batch {batch_num}/{total_batches} timed out after {bt}s"
                )
                for filename, _, _ in batch:
                    batch_results[filename] = {"text": "", "error": "Timeout"}
                last_error = None
                break  # Don't retry timeouts
            except httpx.HTTPStatusError as e:
                logger.error(
                    f"Parser batch {batch_num}/{total_batches} HTTP error: "
                    f"{e.response.status_code} - {e.response.text}"
                )
                for filename, _, _ in batch:
                    batch_results[filename] = {"text": "", "error": str(e)}
                last_error = None
                break  # Don't retry HTTP errors
            except (httpx.ConnectError, OSError) as e:
                # Transient network errors — retry with backoff
                last_error = e
                if attempt < PARSER_MAX_RETRIES:
                    delay = PARSER_RETRY_DELAY * (2 ** attempt)
                    logger.warning(
                        f"Parser batch {batch_num}/{total_batches} connection failed "
                        f"(attempt {attempt + 1}/{PARSER_MAX_RETRIES + 1}): {e}. "
                        f"Retrying in {delay:.1f}s..."
                    )
                    _time.sleep(delay)
                else:
                    logger.error(
                        f"Parser batch {batch_num}/{total_batches} failed after "
                        f"{PARSER_MAX_RETRIES + 1} attempts: {e}"
                    )
            except Exception as e:
                last_error = e
                logger.error(f"Parser batch {batch_num}/{total_batches} failed: {e}")
                break  # Don't retry unknown errors

        # If all retries exhausted for a connection error, record failures
        if last_error is not None:
            for filename, _, _ in batch:
                batch_results[filename] = {"text": "", "error": str(last_error)}

        return batch_results

    # Submit batches concurrently (capped at max_concurrent in-flight)
    batches = [
        (file_items[i:i + PARSER_BATCH_SIZE], i // PARSER_BATCH_SIZE + 1)
        for i in range(0, len(file_items), PARSER_BATCH_SIZE)
    ]

    files_done = 0
    with _BatchPool(max_workers=max_concurrent) as pool:
        futures = {
            pool.submit(_run_batch, batch, batch_num): batch_num
            for batch, batch_num in batches
        }
        for future in _batch_as_completed(futures):
            all_results.update(future.result())
            files_done += len(batches[futures[future] - 1][0])
            if on_progress is not None:
                try:
                    on_progress(files_done, len(file_items))
                except Exception as e:
                    logger.warning(f"Parser progress callback failed: {e}")

    succeeded = sum(1 for r in all_results.values() if "error" not in r)
    logger.info(
        f"Parsing complete: {succeeded}/{len(file_items)} files succeeded"
    )

    return all_results


# Legacy alias for backwards compatibility
def ocr_parse_pdfs_batch(pdf_items, generate_embeddings=False):
    """Legacy function - redirects to parse_files_batch."""
    # Convert (filename, bytes) to (filename, bytes, mime_type)
    file_items = [(filename, file_bytes, "application/pdf") for filename, file_bytes in pdf_items]
    return parse_files_batch(file_items, generate_embeddings)


def get_ocr_embeddings_cache():
    """Legacy alias for get_parser_embeddings_cache."""
    return get_parser_embeddings_cache()


def clear_ocr_cache():
    """Legacy alias for clear_parser_cache."""
    clear_parser_cache()


def find_file_in_directory(filename, directory):
    for root, dirs, files in os.walk(directory):
        if filename in files:
            return os.path.abspath(os.path.join(root, filename))
    return None


def _data_from_push_adapter(dataset, new_files, spec):
    """Materialise items from a push-mode (non-disk) source adapter.

    Returns the same `cleaned_item`-shaped list the rest of the
    pipeline expects, and stashes pre-supplied embeddings into the
    embeddings module's precomputed cache so step 5 short-circuits.
    See ADR-053.
    """
    import asyncio as _asyncio
    from shared.live_sources import build_adapter
    from utils.embeddings import _precomputed_embeddings

    adapter = build_adapter(dataset)
    _asyncio.run(adapter.ensure_ready())

    # If `new_files` is None, materialise *every* known item — this is
    # the initial-ingest path. Adapters expose this via current items
    # cached on disk; we call materialize_items with no filter by
    # passing the discovered id list.
    if new_files is None:
        # The adapter's own scan finds every cached item. A small lazy
        # walk via materialize_items with an empty list won't work —
        # we need the id catalogue. The PushSourceAdapter exposes one
        # via `_scan_all_batches`; use it if available.
        scan = getattr(adapter, "_scan_all_batches", None)
        if scan is not None:
            try:
                cache = scan()
                ids = list(cache.keys())
            except Exception:
                ids = []
        else:
            ids = []
    else:
        ids = list(new_files)

    if not ids:
        logger.info(
            f"live_source[{dataset.id}]: push adapter has no items to materialise"
        )
        return []

    items = _asyncio.run(adapter.materialize_items(ids))

    # Embedding-model lock (ADR-053): if the dataset records a model,
    # every item must agree, otherwise we'd silently mix vector spaces.
    ds_settings = dataset.settings or {}
    locked_model = ds_settings.get("embedding_model")
    locked_dims = ds_settings.get("embedding_dimensions")

    cleaned: list[dict] = []
    skipped_for_dim_mismatch = 0
    for index, item in enumerate(items):
        if item.deleted:
            continue
        # Validate embedding shape if the dataset is locked.
        if spec.provides_embeddings and item.embedding is None:
            logger.warning(
                f"live_source[{dataset.id}]: item {item.id!r} missing embedding"
            )
            continue
        if spec.provides_embeddings and locked_dims is not None:
            if not isinstance(item.embedding, list) or len(item.embedding) != locked_dims:
                skipped_for_dim_mismatch += 1
                continue
        if locked_model is not None:
            payload_model = (item.metadata or {}).get("embeddingModel")
            if payload_model and payload_model != locked_model:
                skipped_for_dim_mismatch += 1
                continue

        # Stash pre-supplied embeddings so step 5 short-circuits.
        # Identifiers are strings here (push sources use dedupKey); the
        # embeddings module already accepts string identifiers.
        if item.embedding is not None:
            _precomputed_embeddings[item.id] = item.embedding

        cleaned.append({
            "identifier": item.id,
            "title": item.title or item.id,
            "text": item.text or "",
            "date": (item.metadata or {}).get("date"),
            "group": (item.metadata or {}).get("group"),
            "link": item.link,
            "image": item.image,
            "file_size_bytes": None,
        })

    if skipped_for_dim_mismatch:
        logger.warning(
            f"live_source[{dataset.id}]: skipped {skipped_for_dim_mismatch} "
            f"item(s) due to embedding model/dimension mismatch with "
            f"locked model={locked_model!r} dims={locked_dims!r}"
        )

    logger.info(
        f"live_source[{dataset.id}]: materialised {len(cleaned)} item(s) "
        f"from push adapter (provides_embeddings={spec.provides_embeddings})"
    )
    return cleaned


# =========================================================================
# Article dating from YAML frontmatter (ADR-064)
# =========================================================================
# Folder / live-folder items are dated by file mtime, which for a corpus
# extracted or synced today collapses every historical article onto the
# extraction date. When the owner opts in via the `date_frontmatter_key`
# setting, we instead read the article's real date out of its leading
# `---` … `---` YAML frontmatter and fall back to mtime only when that's
# absent or unparseable.

# Text formats whose frontmatter we scan. Frontmatter only makes sense for
# hand-authored text; binaries (pdf, images, docx) fall through to mtime.
_FRONTMATTER_TEXT_EXTENSIONS = {
    ".md", ".markdown", ".mdx", ".txt", ".rst", ".html", ".htm",
}

# Frontmatter sits at the very top of a file; only read/decode this many
# bytes. Since dating is on by default, bounding the read keeps the extra
# ingest cost negligible even for a large text corpus.
_FRONTMATTER_HEAD_BYTES = 8192


def _read_frontmatter_head(item, n):
    """Read up to ``n`` leading bytes of a raw_data item.

    For local (live-folder) items with a ``path`` we read only the head off
    disk. For cloud items we fall back to ``_get_item_bytes`` (which fetches
    the object) and slice — text files are small, so this is cheap.
    """
    path = item.get("path")
    if path:
        with open(path, "rb") as f:
            return f.read(n)
    fb = _get_item_bytes(item)
    return fb[:n] if fb else None


def _apply_frontmatter_dates(raw_data, key_spec):
    """Override each text item's ``created`` date from YAML frontmatter.

    Mutates ``raw_data`` in place. Items that aren't text, or whose
    frontmatter has no parseable date, keep their mtime-derived
    ``created``. No-op when ``key_spec`` disables the feature (e.g. "off").
    Pure parsing lives in ``utils.frontmatter``; this only handles item I/O.
    """
    keys = resolve_date_keys(key_spec)
    if not keys:
        return

    overridden = 0
    for item in raw_data:
        name = item.get("name") or ""
        if os.path.splitext(name)[1].lower() not in _FRONTMATTER_TEXT_EXTENSIONS:
            continue
        try:
            head_bytes = _read_frontmatter_head(item, _FRONTMATTER_HEAD_BYTES)
        except Exception as e:  # storage/read hiccup — keep mtime, don't fail
            logger.debug(f"frontmatter: head read failed for {name}: {e}")
            continue
        if not head_bytes:
            continue
        head = head_bytes.decode("utf-8", errors="ignore")
        iso = frontmatter_date_string(head, keys)
        if not iso:
            continue
        item["created"] = iso
        item["_date_source"] = "frontmatter"
        overridden += 1

    if overridden:
        logger.info(
            f"frontmatter dating: dated {overridden}/{len(raw_data)} "
            f"item(s) from frontmatter (keys {keys})"
        )


def get_data_from_folder(dataset, new_files=None, progress=None):
    """Load a folder / live-folder dataset's items.

    ``progress(fraction, message)``, when given, is called ON THIS THREAD as
    parser batches complete (throttled, see ``utils.step_progress``) so the
    pipeline can move the step-2 bar and refresh ``/progress`` while a long
    parse runs. Callers on an event loop wrap it with ``threadsafe_reporter``.
    """
    logger.debug("in get_data_from_folder")

    # Clear parser cache at start of processing
    clear_parser_cache()

    # Check if this is a live folder dataset
    is_live_folder = dataset.data_type == "live_folder"

    # URL-sourced live folders: ensure the adapter has finished any
    # local setup (clone, cache warm, …) before we try to read files.
    # The initial dataset processing path (status=pending) reaches this
    # before the LiveSourceWatcher has had a chance to run a tick, so
    # we drive `ensure_ready()` synchronously here. Subsequent updates
    # are driven by the watcher.
    if is_live_folder and getattr(dataset, "source_type", None):
        import asyncio as _asyncio
        from shared.live_sources import build_adapter, get_source_spec
        spec = get_source_spec(dataset.source_type)
        if spec is None:
            raise RuntimeError(
                f"Unknown source_type {dataset.source_type!r} for dataset {dataset.id}"
            )

        # Push-mode adapters (push, future http_json) don't read from
        # a working tree at all — content lives in the adapter's batch
        # cache. Ask it to materialise the requested ids and short-
        # circuit the rest of this function. See ADR-053.
        if not spec.materialises_on_disk:
            return _data_from_push_adapter(dataset, new_files, spec)

        adapter = build_adapter(dataset, is_processable=is_supported_extension)
        if spec.materialises_on_disk:
            local_root = _asyncio.run(adapter.ensure_ready())
            # Make sure the dataset object reflects the adapter's
            # working root so the rest of this function (which reads
            # `dataset.folder_path`) sees a real path. The DB row was
            # set at create-time but might be stale.
            if dataset.folder_path != local_root:
                dataset.folder_path = local_root
            # Persist the adapter's current sync token so the watcher's
            # first tick (which sees `last_synced_sha=NULL` ⇒ "initial
            # sync" semantics) doesn't re-emit every file we just
            # processed.
            try:
                token = _asyncio.run(adapter.current_sync_token())
                if token:
                    import datetime as _dt
                    from shared.database import get_database, Dataset as _Dataset
                    with next(get_database()) as session:
                        ds = session.query(_Dataset).filter_by(id=dataset.id).first()
                        if ds is not None:
                            ds.last_synced_sha = token
                            ds.last_synced_at = _dt.datetime.utcnow()
                            session.commit()
            except Exception as e:
                logger.warning(
                    f"live_source[{dataset.id}]: failed to persist post-setup token: {e}"
                )

    if is_live_folder:
        # For live folders, use direct local file system access
        logger.debug(f"dataset.folder_path: {dataset.folder_path}")
        
        # Direct filesystem operations for live folders
        if new_files:
            logger.debug("Processing specific new files.")
            # Watcher/reconciliation provides absolute container paths
            # (e.g., /app/datasets/folder/file.pdf). Normalize to relative
            # paths from folder root so link construction uses DATASETS_PATH
            # (host path) correctly via os.path.join.
            files = []
            for f in new_files:
                if os.path.isabs(f):
                    files.append(os.path.relpath(f, dataset.folder_path))
                else:
                    files.append(f)
        else:
            # List files directly from filesystem. Symbolic links are never
            # followed or read: a link inside the watched folder can point
            # anywhere on this machine (os.walk does not descend into a
            # linked directory, but it lists it and lists linked files).
            files = []
            skipped_links = 0
            for root, dirs, filenames in os.walk(dataset.folder_path, followlinks=False):
                linked_dirs = [d for d in dirs if os.path.islink(os.path.join(root, d))]
                for d in linked_dirs:
                    dirs.remove(d)
                skipped_links += len(linked_dirs)
                for filename in filenames:
                    if not filename.startswith("."):  # Skip hidden files
                        file_path = os.path.join(root, filename)
                        if os.path.islink(file_path):
                            skipped_links += 1
                            continue
                        # Store relative path from folder root
                        rel_path = os.path.relpath(file_path, dataset.folder_path)
                        files.append(rel_path)
            logger.info(f"Found {len(files)} files in local folder: {dataset.folder_path}")
            if skipped_links:
                logger.info(f"Skipped {skipped_links} symbolic link(s) under {dataset.folder_path}")

        # ADR-059: apply per-dataset exclude_extensions to the bulk
        # walk above (and to the new_files reconciliation branch). The
        # adapter's is_processable composition handles git-diff time
        # but the initial walk goes through os.walk and never consults
        # the adapter, so without this filter excluded extensions
        # would still land in the first ingest. The exclusion list is
        # stored canonical (lowercase, leading-dot) by the
        # PipelineSettings normalizer, so a case-insensitive splitext
        # check is enough.
        excluded_exts = set(
            (getattr(dataset, "settings", None) or {}).get("exclude_extensions") or []
        )
        if excluded_exts:
            before_count = len(files)
            files = [
                f for f in files
                if os.path.splitext(f)[1].lower() not in excluded_exts
            ]
            logger.info(
                f"live_source[{dataset.id}]: dropped "
                f"{before_count - len(files)} files by exclude_extensions "
                f"{sorted(excluded_exts)}"
            )

        # Get file metadata directly from filesystem.
        # NOTE: We deliberately store the file path here rather than reading
        # bytes upfront. Pre-loading every file's bytes into memory caused
        # multi-GB peaks for large repositories (see fix-memory-leak). The
        # bytes are read lazily per parser batch and per legacy handler via
        # _get_item_bytes(item) / _resolve_to_bytes(source).
        raw_data = []
        for file in files:
            if not file.endswith(".frame"):
                full_path = os.path.join(dataset.folder_path, file)

                # Get file metadata with accurate MIME type
                file_type = get_mime_type(file, mimetypes.guess_type(full_path)[0])
                try:
                    file_stat = os.stat(full_path)
                except OSError as e:
                    logger.warning(f"Skipping {full_path}: stat failed: {e}")
                    continue
                # Use modification time (mtime) — getctime returns inode change time
                # on Linux which is unreliable inside Docker bind mounts
                created = file_stat.st_mtime
                size_bytes = file_stat.st_size
                created_str = datetime.datetime.fromtimestamp(created).strftime("%Y-%m-%dT%H:%M:%S")

                raw_data.append({
                    "name": os.path.basename(file),
                    "type": file_type,
                    "created": created_str,
                    "path": full_path,  # lazy: bytes loaded on demand
                    "size_bytes": size_bytes,
                })
    else:
        # For regular folder datasets, use object storage (S3/GCS).
        # Fetch metadata only — bytes are downloaded on demand per parser
        # batch / legacy handler so we never hold the full dataset in RAM.
        folder_path = "data/" + dataset.slug + "/content/"
        logger.debug(f"Listing files in cloud storage folder: {folder_path}")
        files = list_files_in_folder(folder_path)
        logger.debug(f"Found files: {files}")
        if not files:
            raise Exception(f"No files found in {folder_path}")
        raw_data = []
        for file in files:
            try:
                meta = get_file_metadata_only(file)
            except Exception as e:
                logger.warning(f"Skipping {file}: metadata fetch failed: {e}")
                continue
            raw_data.append(meta)

        # Update MIME types for raw_data based on file extension
        for item in raw_data:
            detected_type = item.get("type")
            item["type"] = get_mime_type(item["name"], detected_type)

    # ADR-064: date each text item from its YAML frontmatter, falling back
    # to the file's mtime. ON by default (auto) — a corpus of Markdown with
    # `date:`/`issue_date:` frontmatter dates itself correctly on first
    # ingest. Set `date_frontmatter_key` to "off" to force mtime, or to a
    # specific key/list to override the auto candidate set. Works for both
    # live-folder (local path) and folder (cloud object) items.
    _date_fm_key = (getattr(dataset, "settings", None) or {}).get("date_frontmatter_key")
    _apply_frontmatter_dates(raw_data, _date_fm_key)

    # =========================================================================
    # UNIVERSAL PARSER: If enabled, batch process ALL supported files
    # =========================================================================
    parser_results = {}
    parser_down = None
    if OCR_PARSING:
        from shared.parser_status import parser_down_reason

        parser_down = parser_down_reason()
        if parser_down:
            logger.warning(
                f"OCR_PARSING is on but the parser service is not running ({parser_down}); "
                "files are read without it (scans and legacy Office files yield no text)"
            )
    if OCR_PARSING and not parser_down:
        # Collect all supported files for batch processing
        parser_file_items = []
        skipped_text = 0
        logger.info(f"OCR_PARSING enabled: Checking {len(raw_data)} files for parser support")
        
        for item in raw_data:
            filename = item["name"]
            stored_type = item.get("type")
            
            # IMPORTANT: Always use extension-based detection for parser eligibility
            # Object stores may not preserve accurate MIME types
            resolved_type = get_mime_type(filename, stored_type)
            
            # Debug logging to trace file processing
            is_supported = is_parser_supported_type(resolved_type)
            logger.info(
                f"File check: {filename} | stored={stored_type} | resolved={resolved_type} | supported={is_supported}"
            )
            
            if is_supported:
                skip = parser_skip_reason(resolved_type)
                if skip == SKIP_VISION_EMBED:
                    # Standalone images are vision-embedded directly instead
                    # of captioned then text-embedded.
                    logger.info(f"Skipping parser captioning for {filename} (PARSER_VISION_EMBEDS=true)")
                    continue
                if skip is not None:
                    # Plain-text / code files: the legacy branch below reads
                    # them straight from disk / object storage, which is all
                    # the parser's TextHandler would do before handing the
                    # text back over HTTP (see utils/parser_routing.py).
                    skipped_text += 1
                    continue

                # Pass a lazy source reference: a path string for live-folder
                # items, a ("cloud", cloud_key) tuple for cloud-storage items
                # (bytes downloaded per-batch inside the parser submitter), or
                # already-resolved bytes/blob if neither is available. This
                # keeps peak memory bounded by PARSER_BATCH_SIZE rather than
                # the full dataset.
                if "path" in item and item["path"]:
                    parser_file_items.append((filename, item["path"], resolved_type))
                elif "cloud_key" in item and item["cloud_key"]:
                    parser_file_items.append(
                        (filename, ("cloud", item["cloud_key"]), resolved_type)
                    )
                else:
                    blob = item.get("content")
                    file_bytes = get_file_bytes_from_blob(blob)
                    if file_bytes:
                        parser_file_items.append((filename, file_bytes, resolved_type))
                    else:
                        logger.warning(f"Could not extract bytes from file: {filename}")
        
        if skipped_text:
            logger.info(
                f"OCR_PARSING: {skipped_text} plain-text/code file(s) read directly "
                f"instead of via the parser service (PARSER_TEXT_FILES=false)"
            )

        # Send all supported files to parser service in one batch
        if parser_file_items:
            logger.info(
                f"OCR_PARSING enabled: Processing {len(parser_file_items)} files "
                f"with Universal Parser Service"
            )
            on_progress = ThrottledProgress(progress) if progress is not None else None
            if on_progress is not None:
                # Publish the total before the first (possibly slow) batch
                # returns, so the tile reads "0/N files parsed" at once.
                on_progress(0, len(parser_file_items))
            parser_results = parse_files_batch(
                file_items=parser_file_items,
                generate_embeddings=PARSER_EMBEDS,
                on_progress=on_progress,
            )
        else:
            logger.debug("No supported files found for parser processing")
    # =========================================================================

    logger.info(f"OCR_PARSING: {OCR_PARSING}, parser_results keys: {list(parser_results.keys())}")

    data = []
    folder_name = os.path.basename(dataset.folder_path) if dataset.folder_path else ""

    # Create temp directory for downloaded extracted images (from parser HTTP URLs)
    extracted_images_dir = f"tmp/{dataset.slug}_extracted_images"
    os.makedirs(extracted_images_dir, exist_ok=True)

    for index, item in enumerate(raw_data):
        # Lazy bytes — only materialize when a code path actually needs them
        # so we don't hold all file contents in RAM at once.
        mime_type = item.get("type")
        filename = item["name"]

        logger.info(f"Processing file: {filename}, type: {mime_type}")

        # Local, directly-readable path to render a thumbnail from, when one
        # exists (live-URL work-tree files). Stays None for local-folder and
        # cloud items, which keep rendering from their `link` as before. The
        # `_` prefix keeps it out of the dynamic metadata table
        # (create_converted_data skips `_`-prefixed keys).
        thumb_path = None

        if is_live_folder:
            # For live folders, store local file path for direct access
            # Thumbnails will be generated from local files and uploaded separately
            # Find the corresponding file path from the original files list
            matching_file = None
            for f in files:
                if os.path.basename(f) == filename:
                    matching_file = f
                    break

            if matching_file:
                if getattr(dataset, "source_type", None):
                    # URL-sourced dataset: ask the adapter to translate
                    # the local item id (work-tree-absolute path) into a
                    # public-facing link. Falls back to file:// for
                    # adapters that return None (e.g. non-GitHub git
                    # remotes).
                    from shared.live_sources import build_adapter
                    abs_path = os.path.join(dataset.folder_path, matching_file)
                    # The work-tree file is directly readable in this
                    # container — render thumbnails from it rather than the
                    # public link (a GitHub /blob/ or Drive /view URL is HTML,
                    # not file bytes, and Drive's is auth-walled). file://
                    # so it routes through the renderer's local-file branch.
                    thumb_path = f"file://{abs_path}"
                    try:
                        _adapter = build_adapter(dataset)
                        link = _adapter.link_for(abs_path) or f"file://{abs_path}"
                    except Exception as e:
                        logger.warning(
                            f"live_source[{dataset.id}]: link_for failed ({e}); "
                            f"falling back to file://"
                        )
                        link = f"file://{abs_path}"
                    logger.debug(f"URL source file link: {link}")
                else:
                    # Store the HOST path in the link (meaningful on the
                    # user's machine; container readers remap it back).
                    # folder_path may be nested arbitrarily deep under the
                    # mount, so translate the prefix rather than assuming
                    # it is a direct child of DATASETS_PATH.
                    container_mount = "/app/datasets"
                    if dataset.folder_path == container_mount or dataset.folder_path.startswith(container_mount + "/"):
                        host_folder = (DATASETS_PATH or "") + dataset.folder_path[len(container_mount):]
                    else:
                        # Native mode: folder_path is already a host path
                        # (and with free navigation may live outside
                        # DATASETS_PATH entirely).
                        host_folder = dataset.folder_path
                    full_path = os.path.join(host_folder, matching_file)
                    link = f"file://{full_path}"
                    logger.debug(f"Live folder file path stored: {link}")
            else:
                logger.warning(f"Could not find matching file for item: {filename}")
                link = None
        else:
            # For regular folder datasets the file is an object of this
            # deployment's bucket, data/<slug>/content/<filename>, and the
            # link is the app-server path that serves it under the dataset's
            # access rules (ADR-083) — never a URL into the bucket, which is
            # private. The name comes from the storage key when the listing
            # carried one (it is what the object is actually stored as), else
            # from the GCP Blob, else from the item itself.
            cloud_key = item.get("cloud_key")
            cloud_blob = item.get("content")
            if cloud_key:
                stored_name = str(cloud_key).rsplit("/", 1)[-1]
            elif cloud_blob is not None and not isinstance(cloud_blob, bytes):
                stored_name = str(cloud_blob.name).rsplit("/", 1)[-1]  # GCP Blob fallback
            else:
                stored_name = filename
            link = content_link(dataset.slug, stored_name)
            logger.debug(f"content link: {link}")

        text = ""
        image_url = None

        if item["type"] == "text/plain":
            text_bytes = _get_item_bytes(item)
            if text_bytes is not None:
                text = content_to_text(text_bytes)
                text = tokenize_divide_text(text)
        logger.info(f"Checking parser results for file: {filename}")


        # =====================================================================
        # Check if we have parser results for this file
        # =====================================================================
        if OCR_PARSING and filename in parser_results:
            logger.info(f"Found parser results for {filename}")
            parser_result = parser_results[filename]
            text = parser_result.get("text", "")
            has_images = parser_result.get("has_images", False)
            image_count = parser_result.get("image_count", 0)

            # Fall through to legacy handlers if text is empty
            # This handles cases where parser "succeeded" but returned no text
            # (e.g., VLM captioning failed, encrypted PDF, corrupted document)
            if not text:
                if parser_result.get("error"):
                    logger.warning(f"Parser failed for {filename}: {parser_result.get('error')}")
                else:
                    logger.warning(f"Parser returned empty text for {filename}, falling back to legacy handlers")
                # Fall through to legacy handlers below
            elif has_images and image_count > 0 and mime_type in PARSER_DOCUMENT_TYPES:
                # ---------------------------------------------------------
                # Document with images: split into text chunks + image items
                # ---------------------------------------------------------
                text_sections, image_captions = parse_text_and_image_sections(text)

                # Guard: if no markers were found (e.g. VLM captioning failed,
                # so text_content was plain text without [TEXT]/[IMAGE] markers),
                # fall through to the normal text-only path below.
                if not text_sections and not image_captions:
                    logger.warning(
                        f"No [TEXT]/[IMAGE] markers found for {filename} "
                        f"(has_images={has_images}, image_count={image_count}). "
                        f"Falling back to normal text processing."
                    )
                    text = tokenize_divide_text(text)
                    cleaned_item = {
                        "identifier": index,
                        "title": filename,
                        "text": text,
                        "date": item["created"],
                        "group": mime_type,
                        "link": link,
                        "image": None,
                        "file_size_bytes": item.get('size_bytes') or item.get('size'),
                        "_thumb_path": thumb_path,
                    }
                    data.append(cleaned_item)
                    continue

                logger.info(f"Splitting {filename} into text + {len(image_captions)} image items")

                # --- Text data item(s) ---
                if text_sections:
                    combined_text = "\n\n".join(text_sections)
                    text_chunks = tokenize_divide_text(combined_text)
                    cleaned_item = {
                        "identifier": index,
                        "title": filename,
                        "text": text_chunks,
                        "date": item["created"],
                        "group": mime_type,
                        "link": link,
                        "image": None,
                        "file_size_bytes": item.get('size_bytes') or item.get('size'),
                        "_thumb_path": thumb_path,
                    }
                    data.append(cleaned_item)

                # --- Image data items ---
                # Each caption becomes a separate data point with a unique title
                # so it gets its own embedding position and thumbnail.
                # Download extracted images from parser immediately so we don't
                # depend on the parser staying up through the embedding step.
                image_filenames = parser_result.get("image_filenames", [])
                num_image_items = 0
                for img_idx, caption in enumerate(image_captions):
                    img_title = f"{filename}::image_{img_idx}"
                    caption_chunks = tokenize_divide_text(caption)

                    # Download image from parser and save locally
                    img_thumb_path = None
                    if img_idx < len(image_filenames):
                        img_url = f"{OCR_PARSER_URL}/images/{image_filenames[img_idx]}"
                        img_group = "image/png"
                        local_img = _download_parser_image(img_url, extracted_images_dir, f"{index}_{img_idx}.png")
                        if local_img:
                            # _thumb_path is the local source for thumbnail
                            # generation — readable by the processing-server.
                            # `link` stays as the parent PDF's public URL so
                            # the selection panel's "Open file" works in the
                            # browser. Previously `link` was set to
                            # `file://{local_img}` and the browser rejected
                            # it with "Not allowed to load local resource".
                            img_thumb_path = f"file://{local_img}"
                    else:
                        img_group = mime_type

                    img_item = {
                        "identifier": index,
                        "title": img_title,
                        "text": caption_chunks,
                        "date": item["created"],
                        "group": img_group,
                        "link": link,
                        "image": None,
                        "file_size_bytes": item.get('size_bytes') or item.get('size'),
                    }
                    if img_thumb_path:
                        img_item["_thumb_path"] = img_thumb_path
                    data.append(img_item)
                    num_image_items += 1

                text_chunk_count = len(text_sections)
                logger.info(
                    f"Created {text_chunk_count} text section(s) and "
                    f"{num_image_items} image items for {filename}"
                )
                continue  # Skip legacy handling
            else:
                logger.info(f"Using parser text for {filename}, length: {len(text)}")
                text = tokenize_divide_text(text)

                # Handle images - set image_url for display
                if mime_type in PARSER_IMAGE_TYPES:
                    image_url = link

                # Build cleaned item with parser result
                cleaned_item = {
                    "identifier": index,
                    "title": filename,
                    "text": text,
                    "date": item["created"],
                    "group": mime_type,
                    "link": link,
                    "image": image_url,
                    "file_size_bytes": item.get('size_bytes') or item.get('size'),
                    "_thumb_path": thumb_path,
                }
                data.append(cleaned_item)
                continue  # Skip legacy handling

        # =====================================================================
        # Legacy handlers (fallback when parser not used or failed).
        # Bytes are read lazily here and released when this loop iteration ends.
        # =====================================================================
        if mime_type == "text/plain" or mime_type in PARSER_TEXT_TYPES:
            try:
                fb = _get_item_bytes(item)
                if fb is None:
                    text = ""
                else:
                    text = content_to_text(fb)
                    text = tokenize_divide_text(text)
            except Exception as e:
                logger.warning(f"Error reading text file {filename}: {e}")
                text = ""

        elif mime_type == "application/rtf":
            try:
                fb = _get_item_bytes(item)
                if fb is None:
                    text = ""
                else:
                    content = fb.decode("utf-8", errors="ignore")
                    text = rtf_to_text(content)
                    text = tokenize_divide_text(text)
                    logger.debug(f"RTF Text Sample: {text[:100]}")
            except Exception as e:
                logger.warning(f"Error processing RTF file: {filename}, Error: {e}")
                text = f"Error reading RTF content: {str(e)}"

        elif mime_type == "application/pdf":
            logger.debug("Processing PDF with pypdfium2 (fallback)")
            fb = _get_item_bytes(item)
            if fb is None:
                text = ""
            else:
                text = pdf_content_to_text(fb)
                text = tokenize_divide_text(text)
                logger.debug(f"pdf text type: {type(text)}")

        elif mime_type in PARSER_SPREADSHEET_TYPES:
            # Fallback: Try to read CSV as text
            if mime_type == "text/csv":
                try:
                    fb = _get_item_bytes(item)
                    if fb is None:
                        text = ""
                    else:
                        text = content_to_text(fb)
                        text = tokenize_divide_text(text)
                except Exception as e:
                    logger.warning(f"Error reading CSV {filename}: {e}")
                    text = ""
            else:
                # Excel files need the parser service
                logger.warning(f"Excel file {filename} requires parser service (OCR_PARSING=false)")
                text = f"[Excel file - requires OCR_PARSING=true to process]"
            
        elif mime_type in PARSER_IMAGE_TYPES:
            # Images - store link but no automatic text without VLM
            # If we reach here, it means parser VLM captioning failed and there's no fallback
            if OCR_PARSING:
                logger.warning(
                    f"Image {filename} has no text content - VLM captioning may have failed. "
                    f"Check if IMAGE_CAPTIONING=true and MLX VLM is available."
                )
            # Use filename as minimal text so embedding isn't meaningless.
            # Without VLM captioning, we have no content to embed — but the filename
            # at least provides some differentiation vs all images getting "None".
            text = tokenize_divide_text(filename)
            image_url = link

        # Author-region chunking (ADR-058). For git-sourced datasets
        # with code_chunking_method="author", split each file into one
        # cleaned_item per contiguous same-author run of git blame.
        # Chunks share `_sister_id=index` so `create_converted_data`
        # groups them under one sister value (the UI joins on it).
        if (
            _author_chunking_enabled(dataset)
            and is_live_folder
            and getattr(dataset, "source_type", None) == "git"
            and matching_file
            and _is_chunkable_for_blame(mime_type, filename)
        ):
            chunks = _author_chunks_for(dataset, matching_file)
            if chunks:
                for chunk in chunks:
                    data.append({
                        "identifier": index,
                        "title": filename,
                        "text": chunk.text,
                        "date": chunk.commit_date,
                        "group": mime_type,
                        "link": _link_with_lines(
                            dataset, matching_file, link,
                            chunk.chunk_start_line, chunk.chunk_end_line,
                        ),
                        "image": image_url,
                        "file_size_bytes": len(chunk.text.encode("utf-8")),
                        "_sister_id": index,
                        "author_name": chunk.author_name,
                        "author_email": chunk.author_email,
                        "commit_sha": chunk.commit_sha,
                        "commit_date": chunk.commit_date,
                        "chunk_start_line": chunk.chunk_start_line,
                        "chunk_end_line": chunk.chunk_end_line,
                        "source_file": matching_file,
                    })
                continue
            # If chunking failed (blame error, empty), fall through to
            # the legacy one-item-per-file path below.

        cleaned_item = {
            "identifier": index,
            "title": filename,
            "text": text,
            "date": item["created"],
            "group": mime_type,
            "link": link,
            "image": image_url,
            "file_size_bytes": item.get('size_bytes') or item.get('size'),  # Support both local and cloud storage
        }
        data.append(cleaned_item)

    # Drop heavy parser text content now that `data` carries the tokenized
    # versions. The embeddings cache (small float vectors) is preserved for
    # the GENERATING_EMBEDDINGS step. Force GC to release peak allocations
    # before the next pipeline step starts.
    global _parser_results_cache
    _parser_results_cache = {}
    parser_results.clear()
    raw_data.clear()
    gc.collect()

    return data


def clean_text(value):
    if value is None:
        return ""
    try:
        return str(value).encode("utf-8", "replace").decode("utf-8").replace("\x00", "").strip()
    except Exception as e:
        logger.warning(f"Failed to clean value: {value}, Error: {e}")
        return ""

 
def create_converted_data(
    raw_data,
    converted_data_file,
    identifier,
    text,
    title,
    sisters,
    static_fields,
    date=None,
    link=None,
    image=None,
    group=None,
):
    print("creating new converted data")
    clear_file(converted_data_file)
    counter = 1

    logger.debug(f"raw_data type: {type(raw_data)}")
    try:
        logger.debug(f"raw_data len: {len(raw_data)}")
    except Exception as e:
        logger.debug(f"raw_data is not list-like: {e}")

    if isinstance(raw_data, list):
        logger.debug(f"Sample raw_data item: {raw_data[0] if raw_data else 'Empty list'}")
    else:
        logger.debug("raw_data is not a list – possibly a generator or None")


    for index, item in enumerate(tqdm(raw_data, desc="Processing Items:", disable=not sys.stdout.isatty())):
        logger.debug(f"Processing item {index}: {item.get('title')}")
        try:
            # text() returns a list of text chunks sized to fit the embedding model's context window
            text_chunks = text(item)
            logger.debug(f"Text chunks: {len(text_chunks) if text_chunks else 'None'}")
        except Exception as e:
            logger.error(f"Failed to process item {index}: {e}")
            continue
        try:
            # Don't pass date through clean_text - it should remain a datetime object
            parsed_date = date(item) if date is not None else None
        except Exception as e:
            logger.warning(f"Failed to parse date for item {index}: {e}")
            parsed_date = None

        # Compute full text content for file size estimation
        full_text = clean_text(" ".join(str(c) for c in text_chunks))

        # For folder uploads: use actual file size from metadata
        # For CSV uploads: calculate size of text content for each row
        if "file_size_bytes" in item and item["file_size_bytes"]:
            size_bytes = item["file_size_bytes"]
        else:
            size_bytes = len(full_text.encode('utf-8')) if full_text else 0

        # Pre-compute fields that are the same for every chunk of this item
        item_title = clean_text(str(title(item)))
        item_link = clean_text(link(item)) if link(item) is not None else None
        item_image = image(item) if image is not None else None
        item_group = group(item) if group is not None else None
        date_for_json = parsed_date.isoformat() if isinstance(parsed_date, datetime.datetime) else parsed_date

        # Each chunk becomes a separate record (siblings share sister_index).
        # Items can override the per-item sister_index via `_sister_id` so
        # multiple raw_data items can be grouped under one sister value
        # (used by ADR-058 author chunking: N items from the same source
        # file all share `_sister_id=source_file_index`).
        sister_index = item.get("_sister_id", counter)
        for chunk in text_chunks:

            converted_data = {
                "identifier": identifier(counter),
                "text": clean_text(str(chunk)),
                "title": item_title,
                "sisters": sisters(sister_index),
                "date": date_for_json,
                "link": item_link,
                "image": item_image,
                "group": item_group,
                "file_size_bytes": size_bytes,
            }



            # add both static object fields and metadata fields from `item` into `converted_data`.
            # `_`-prefixed fields are internal hints (e.g. `_sister_id`) and
            # must not leak into the dynamic metadata table.
            for field, value in item.items():
                if field.startswith("_"):
                    continue
                if field not in static_fields:
                    converted_data[field] = value

            append_to_jsonl(json.dumps(converted_data), converted_data_file)
            counter += 1

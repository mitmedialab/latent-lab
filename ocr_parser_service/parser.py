"""
Universal File Parser with Ollama embedding support.

This module provides parsing for all supported file types:
- Text/Code files
- Spreadsheets (CSV, Excel)
- Documents (PDF, DOCX, PPTX)
- Images (PNG, JPEG, HEIC, etc.)

Embeddings are generated via Ollama API.
"""

import logging
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
import mimetypes

import httpx

# Import file handlers
from config import (
    FileCategory,
    ProcessingConfig,
    get_file_category,
    is_supported_file,
    FILE_EXTENSION_MAP,
)
from file_handlers import process_file, ParsedContent

log = logging.getLogger(__name__)

# Configuration from environment
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://ollama:11434")
OLLAMA_EMBEDDING_MODEL = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
PARSER_EMBEDS = os.getenv("PARSER_EMBEDS", "false").lower() == "true"
PDF_BATCH_WORKERS = int(os.getenv("PDF_BATCH_WORKERS", "4"))
OLLAMA_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))
PARSER_FILE_TIMEOUT = int(os.getenv("PARSER_FILE_TIMEOUT", "600"))  # Per-file timeout in seconds


@dataclass
class ParseResult:
    """Result from parsing a single file."""
    filename: str
    text: str  # Concatenated text from all chunks
    chunks: list[dict]  # List of chunk dictionaries
    file_category: str  # Category of the file
    embedding: Optional[list[float]] = None  # Pre-computed embedding if enabled
    success: bool = True
    error: Optional[str] = None
    processing_time: float = 0.0
    has_images: bool = False
    image_count: int = 0
    image_filenames: list[str] = field(default_factory=list)  # Relative paths for serving extracted images


def get_ollama_embedding(
    text: str,
    model: str = None,
    timeout: int = None,
) -> Optional[list[float]]:
    """
    Get embedding from Ollama API.
    
    Args:
        text: Text to embed
        model: Ollama model to use (default: nomic-embed-text)
        timeout: Request timeout in seconds
        
    Returns:
        Embedding vector or None if failed
    """
    model = model or OLLAMA_EMBEDDING_MODEL
    timeout = timeout or OLLAMA_TIMEOUT
    
    if not text or not text.strip():
        log.warning("Empty text provided for embedding")
        return None
    
    # Truncate very long texts (Ollama has limits)
    max_chars = 8000
    if len(text) > max_chars:
        text = text[:max_chars]
        log.debug(f"Truncated text to {max_chars} chars for embedding")
    
    try:
        endpoint = f"{OLLAMA_BASE_URL}/api/embeddings"
        
        with httpx.Client(timeout=timeout) as client:
            response = client.post(
                endpoint,
                json={
                    "model": model,
                    "prompt": text,
                }
            )
            response.raise_for_status()
            data = response.json()
            
            embedding = data.get("embedding")
            if embedding:
                log.debug(f"Got embedding with {len(embedding)} dimensions")
                return embedding
            else:
                log.warning("No embedding in Ollama response")
                return None
                
    except httpx.TimeoutException:
        log.error(f"Ollama embedding request timed out after {timeout}s")
        return None
    except httpx.HTTPStatusError as e:
        log.error(f"Ollama HTTP error: {e.response.status_code} - {e.response.text}")
        return None
    except Exception as e:
        log.error(f"Ollama embedding failed: {e}")
        return None


def get_ollama_embeddings_batch(
    texts: list[str],
    model: str = None,
) -> list[Optional[list[float]]]:
    """
    Get embeddings for multiple texts.
    
    Note: Ollama doesn't support batch embeddings natively,
    so we call the API for each text sequentially.
    
    Args:
        texts: List of texts to embed
        model: Ollama model to use
        
    Returns:
        List of embeddings (None for failed ones)
    """
    return [get_ollama_embedding(text, model) for text in texts]


def get_supported_extensions() -> list[str]:
    """Get list of all supported file extensions."""
    return list(FILE_EXTENSION_MAP.keys())


def get_mime_to_category() -> dict[str, FileCategory]:
    """Map MIME types to file categories."""
    mime_map = {}
    
    # Text types
    text_mimes = [
        "text/plain", "text/x-python", "text/javascript", "text/typescript",
        "text/html", "text/css", "text/markdown", "text/x-yaml", "text/xml",
        "application/json", "application/javascript", "application/x-sh",
    ]
    for mime in text_mimes:
        mime_map[mime] = FileCategory.TEXT
    
    # Spreadsheet types
    mime_map["text/csv"] = FileCategory.SPREADSHEET
    mime_map["application/vnd.ms-excel"] = FileCategory.SPREADSHEET
    mime_map["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"] = FileCategory.SPREADSHEET
    
    # Document types
    mime_map["application/pdf"] = FileCategory.DOCUMENT
    mime_map["application/vnd.openxmlformats-officedocument.wordprocessingml.document"] = FileCategory.DOCUMENT
    mime_map["application/msword"] = FileCategory.DOCUMENT
    mime_map["application/vnd.openxmlformats-officedocument.presentationml.presentation"] = FileCategory.DOCUMENT
    mime_map["application/vnd.ms-powerpoint"] = FileCategory.DOCUMENT
    
    # Image types
    image_mimes = [
        "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp",
        "image/bmp", "image/tiff", "image/heic", "image/heif",
    ]
    for mime in image_mimes:
        mime_map[mime] = FileCategory.IMAGE
    
    return mime_map


def parse_single_file(
    file_bytes: bytes,
    filename: str,
    output_dir: str = "/tmp/parser_output",
) -> ParseResult:
    """
    Parse a single file and extract text/content.
    
    Args:
        file_bytes: Raw file bytes
        filename: Original filename
        output_dir: Directory for temporary output files
        
    Returns:
        ParseResult with extracted content
    """
    start_time = time.time()
    
    # Get file extension and category
    ext = Path(filename).suffix.lower()
    category = get_file_category(filename)
    
    if category is None:
        return ParseResult(
            filename=filename,
            text="",
            chunks=[],
            file_category="unknown",
            success=False,
            error=f"Unsupported file type: {ext}",
            processing_time=time.time() - start_time,
        )
    
    try:
        # Write bytes to temp file
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        
        try:
            # Create output directory for this file
            file_output_dir = Path(output_dir) / Path(filename).stem
            file_output_dir.mkdir(parents=True, exist_ok=True)
            
            # Process with appropriate handler
            config = ProcessingConfig(
                output_dir=str(file_output_dir),
            )
            
            parsed_content: ParsedContent = process_file(
                file_path=tmp_path,
                output_dir=file_output_dir,
                config=config,
            )
            
            # Extract text from chunks
            if parsed_content.text_chunks:
                chunks_dict = [
                    {
                        "id": chunk.id,
                        "text": chunk.text,
                        "raw_text": getattr(chunk, "raw_text", chunk.text),
                        "page_numbers": getattr(chunk, "page_numbers", None),
                        "title": getattr(chunk, "title", None),
                    }
                    for chunk in parsed_content.text_chunks
                ]

                # When images are present and text_content has [TEXT]/[IMAGE]
                # markers, use the marked-up version so downstream can split
                # text vs image sections. Otherwise use plain concatenation.
                if (parsed_content.images
                        and parsed_content.text_content
                        and "[IMAGE]" in parsed_content.text_content):
                    concatenated_text = parsed_content.text_content
                else:
                    texts = [chunk.text for chunk in parsed_content.text_chunks]
                    concatenated_text = "\n\n".join(texts)
            elif parsed_content.text_content:
                # For files without chunking, use raw text
                concatenated_text = parsed_content.text_content
                chunks_dict = [{
                    "id": 0,
                    "text": parsed_content.text_content,
                    "raw_text": parsed_content.text_content,
                }]
            else:
                concatenated_text = ""
                chunks_dict = []
            
            # Check for images
            has_images = len(parsed_content.images) > 0
            image_count = len(parsed_content.images)

            # Save extracted images to predictable paths for serving via HTTP.
            # Order matches [IMAGE] blocks in text_content (both from image_records).
            image_filenames: list[str] = []
            if has_images:
                file_stem = Path(filename).stem
                served_dir = file_output_dir / "served_images"
                served_dir.mkdir(parents=True, exist_ok=True)
                for idx, img_rec in enumerate(parsed_content.images):
                    img_filename = f"{idx}.png"
                    img_save_path = served_dir / img_filename
                    try:
                        img_rec.image.save(str(img_save_path), format="PNG")
                        # Relative path from parser output root
                        rel_path = f"{file_stem}/served_images/{img_filename}"
                        image_filenames.append(rel_path)
                    except Exception as img_err:
                        log.warning(f"Failed to save image {idx} from {filename}: {img_err}")
                log.info(f"Saved {len(image_filenames)} extracted images for {filename}")

            processing_time = time.time() - start_time
            log.info(
                f"Parsed {filename}: {len(chunks_dict)} chunks, "
                f"{image_count} images in {processing_time:.2f}s"
            )

            return ParseResult(
                filename=filename,
                text=concatenated_text,
                chunks=chunks_dict,
                file_category=category.value,
                success=True,
                processing_time=processing_time,
                has_images=has_images,
                image_count=image_count,
                image_filenames=image_filenames,
            )
            
        finally:
            # Clean up temp file
            Path(tmp_path).unlink(missing_ok=True)
            
    except Exception as e:
        log.error(f"Error parsing {filename}: {e}")
        return ParseResult(
            filename=filename,
            text="",
            chunks=[],
            file_category=category.value if category else "unknown",
            success=False,
            error=str(e),
            processing_time=time.time() - start_time,
        )


class UniversalFileParser:
    """
    Universal file parser with parallel processing and Ollama embedding support.
    """
    
    def __init__(
        self,
        max_workers: int = PDF_BATCH_WORKERS,
        output_dir: str = "/tmp/parser_output",
    ):
        self.max_workers = max_workers
        self.output_dir = output_dir
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        
        # Ensure output directory exists
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        
        log.info(
            f"UniversalFileParser initialized: "
            f"max_workers={max_workers}, "
            f"PARSER_EMBEDS={PARSER_EMBEDS}, "
            f"OLLAMA_BASE_URL={OLLAMA_BASE_URL}"
        )
    
    def parse_single(
        self,
        file_bytes: bytes,
        filename: str,
        generate_embedding: bool = False,
    ) -> ParseResult:
        """Parse a single file."""
        result = parse_single_file(
            file_bytes=file_bytes,
            filename=filename,
            output_dir=self.output_dir,
        )
        
        # Generate embedding if requested and successful
        if generate_embedding and result.success and result.text:
            embedding = get_ollama_embedding(result.text)
            if embedding:
                result.embedding = embedding
        
        return result
    
    def parse_batch(
        self,
        files: list[tuple[bytes, str]],  # List of (bytes, filename)
        generate_embeddings: bool = False,
    ) -> list[ParseResult]:
        """
        Parse multiple files in parallel.

        Args:
            files: List of (file_bytes, filename) tuples
            generate_embeddings: Whether to generate embeddings

        Returns:
            List of ParseResult objects
        """
        if not files:
            return []

        start_time = time.time()
        log.info(f"Starting batch parse of {len(files)} files with {self.max_workers} workers")

        results: list[ParseResult] = list(self._iter_batch(files, generate_embeddings))

        total_time = time.time() - start_time
        successful = sum(1 for r in results if r.success)
        log.info(
            f"Batch parse complete: {successful}/{len(files)} successful "
            f"in {total_time:.2f}s"
        )

        return results

    def parse_batch_stream(
        self,
        files: list[tuple[bytes, str]],
        generate_embeddings: bool = False,
    ):
        """
        Parse multiple files in parallel, yielding each ParseResult as it completes.
        Same logic as parse_batch but as a generator for streaming responses.
        """
        if not files:
            return

        log.info(f"Starting streaming batch parse of {len(files)} files with {self.max_workers} workers")
        yield from self._iter_batch(files, generate_embeddings)

    def _iter_batch(
        self,
        files: list[tuple[bytes, str]],
        generate_embeddings: bool = False,
    ):
        """Internal generator: submit files to thread pool and yield results as they complete.

        Enforces a hard per-file deadline: any file that hasn't completed within
        PARSER_FILE_TIMEOUT seconds of batch submission is cancelled and yielded
        as a timeout error.
        """
        import time as _time

        submit_time = _time.monotonic()
        deadline = submit_time + PARSER_FILE_TIMEOUT

        futures = {
            self.executor.submit(
                parse_single_file,
                file_bytes,
                filename,
                self.output_dir,
            ): filename
            for file_bytes, filename in files
        }

        remaining = dict(futures)  # copy — we'll pop completed ones

        while remaining:
            # Wait for the next future to complete, but only until the deadline
            wait_secs = max(0, deadline - _time.monotonic())
            done, _ = wait(remaining.keys(), timeout=wait_secs, return_when=FIRST_COMPLETED)

            if not done:
                # Deadline reached with futures still running — cancel them
                for future, filename in remaining.items():
                    log.error(f"Timed out parsing {filename} after {PARSER_FILE_TIMEOUT}s — cancelling")
                    future.cancel()
                    yield ParseResult(
                        filename=filename,
                        text="",
                        chunks=[],
                        file_category="unknown",
                        success=False,
                        error=f"Timed out after {PARSER_FILE_TIMEOUT}s",
                    )
                break

            for future in done:
                filename = remaining.pop(future)
                try:
                    result = future.result()
                except Exception as e:
                    log.error(f"Failed to parse {filename}: {e}")
                    result = ParseResult(
                        filename=filename,
                        text="",
                        chunks=[],
                        file_category="unknown",
                        success=False,
                        error=str(e),
                    )

                # Generate embedding inline if requested
                if generate_embeddings and PARSER_EMBEDS and result.success and result.text:
                    embedding = get_ollama_embedding(result.text)
                    if embedding:
                        result.embedding = embedding

                yield result
    
    def shutdown(self):
        """Shutdown the thread pool."""
        self.executor.shutdown(wait=True)
        log.info("UniversalFileParser shutdown complete")


# Global parser instance
_parser_instance: Optional[UniversalFileParser] = None


def get_parser() -> UniversalFileParser:
    """Get or create the global parser instance."""
    global _parser_instance
    if _parser_instance is None:
        _parser_instance = UniversalFileParser()
    return _parser_instance


def check_ollama_connection() -> bool:
    """Check if Ollama is accessible."""
    try:
        with httpx.Client(timeout=5) as client:
            response = client.get(f"{OLLAMA_BASE_URL}/api/tags")
            return response.status_code == 200
    except Exception as e:
        log.warning(f"Cannot connect to Ollama at {OLLAMA_BASE_URL}: {e}")
        return False

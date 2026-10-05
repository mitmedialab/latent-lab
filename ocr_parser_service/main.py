"""
Universal File Parser Service - FastAPI Server

This service provides REST API endpoints for parsing various file types
with optional Ollama-based embedding generation.

Supported file types:
- Text/Code: .py, .js, .ts, .txt, .md, .json, .html, .css, .yaml, etc.
- Spreadsheets: .csv, .xlsx, .xls
- Documents: .pdf, .docx, .pptx
- Images: .png, .jpg, .jpeg, .heic, .webp, .gif, etc.

Endpoints:
- GET /health - Health check
- GET /supported-types - List supported file types
- POST /parse - Parse a single file
- POST /parse-batch - Parse multiple files in parallel
- POST /parse-batch-stream - Parse multiple files, streaming NDJSON results per file
- POST /parse-and-embed - Parse with Ollama embedding generation
"""

import asyncio
import json
import logging
import os
import time
from typing import Optional

from pathlib import Path

from fastapi import FastAPI, File, UploadFile, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from parser import (
    get_parser,
    ParseResult,
    PARSER_EMBEDS,
    OLLAMA_BASE_URL,
    OLLAMA_EMBEDDING_MODEL,
    get_supported_extensions,
    check_ollama_connection,
)
from config import FILE_EXTENSION_MAP, FileCategory

# Import vision embedder for nomic-embed-vision
try:
    from vision_embedder import (
        get_image_embedding,
        get_image_embeddings_batch,
        is_vision_embed_available,
        VISION_EMBED_MODEL,
        VISION_EMBED_DIM,
    )
    VISION_EMBED_AVAILABLE = True
except ImportError as e:
    VISION_EMBED_AVAILABLE = False
    logging.getLogger(__name__).warning(f"Vision embedder not available: {e}")

# Import VLM health check for diagnostics
try:
    from file_handlers.image_handler import (
        check_vlm_health,
        clear_vlm_cache,
        HAS_MLX,
        MLX_LOAD_ERROR,
        VLM_MAX_RETRIES,
        VLM_TIMEOUT,
    )
    VLM_DIAGNOSTICS_AVAILABLE = True
except ImportError as e:
    VLM_DIAGNOSTICS_AVAILABLE = False
    log = logging.getLogger(__name__)
    log.warning(f"VLM diagnostics not available: {e}")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title="Universal File Parser Service",
    description="Parse text, spreadsheets, documents, and images with optional Ollama embeddings",
    version="2.0.0",
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Response models
class ChunkResponse(BaseModel):
    id: int
    text: str
    raw_text: str
    page_numbers: Optional[list[int]] = None
    title: Optional[str] = None


class ParseResponse(BaseModel):
    filename: str
    text: str
    chunks: list[ChunkResponse]
    file_category: str
    success: bool
    error: Optional[str] = None
    processing_time: float = 0.0
    has_images: bool = False
    image_count: int = 0
    image_filenames: list[str] = []


class ParseWithEmbeddingResponse(BaseModel):
    filename: str
    text: str
    chunks: list[ChunkResponse]
    file_category: str
    embedding: Optional[list[float]] = None
    success: bool
    error: Optional[str] = None
    processing_time: float = 0.0
    has_images: bool = False
    image_count: int = 0
    image_filenames: list[str] = []


class BatchParseResponse(BaseModel):
    results: list[ParseResponse]
    processing_time_seconds: float
    files_processed: int
    files_successful: int


class BatchParseWithEmbeddingResponse(BaseModel):
    results: list[ParseWithEmbeddingResponse]
    model_id: Optional[str] = None
    embedding_dim: Optional[int] = None
    processing_time_seconds: float
    files_processed: int
    files_successful: int


class HealthResponse(BaseModel):
    status: str
    parser_embeds_enabled: bool
    ollama_url: str
    ollama_model: str
    ollama_connected: bool
    version: str


class SupportedTypesResponse(BaseModel):
    extensions: list[str]
    categories: dict[str, list[str]]


class VLMHealthResponse(BaseModel):
    """VLM system health status."""
    vlm_available: bool
    mlx_available: bool
    mlx_load_error: Optional[str] = None
    heif_support: bool
    cached_models: list[str]
    failed_models: dict[str, str]
    lock_available: bool
    mlx_device: Optional[str] = None
    mlx_device_error: Optional[str] = None
    config: dict


class VLMClearCacheResponse(BaseModel):
    """Response from clearing VLM cache."""
    success: bool
    message: str


def parse_result_to_response(result: ParseResult) -> ParseResponse:
    """Convert ParseResult to ParseResponse."""
    return ParseResponse(
        filename=result.filename,
        text=result.text,
        chunks=[
            ChunkResponse(
                id=c["id"],
                text=c["text"],
                raw_text=c.get("raw_text", c["text"]),
                page_numbers=c.get("page_numbers"),
                title=c.get("title"),
            )
            for c in result.chunks
        ],
        file_category=result.file_category,
        success=result.success,
        error=result.error,
        processing_time=result.processing_time,
        has_images=result.has_images,
        image_count=result.image_count,
        image_filenames=result.image_filenames,
    )


def parse_result_to_embedding_response(result: ParseResult) -> ParseWithEmbeddingResponse:
    """Convert ParseResult to ParseWithEmbeddingResponse."""
    return ParseWithEmbeddingResponse(
        filename=result.filename,
        text=result.text,
        chunks=[
            ChunkResponse(
                id=c["id"],
                text=c["text"],
                raw_text=c.get("raw_text", c["text"]),
                page_numbers=c.get("page_numbers"),
                title=c.get("title"),
            )
            for c in result.chunks
        ],
        file_category=result.file_category,
        embedding=result.embedding,
        success=result.success,
        error=result.error,
        processing_time=result.processing_time,
        has_images=result.has_images,
        image_count=result.image_count,
        image_filenames=result.image_filenames,
    )


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint."""
    ollama_connected = await asyncio.to_thread(check_ollama_connection)
    
    return HealthResponse(
        status="healthy",
        parser_embeds_enabled=PARSER_EMBEDS,
        ollama_url=OLLAMA_BASE_URL,
        ollama_model=OLLAMA_EMBEDDING_MODEL,
        ollama_connected=ollama_connected,
        version="2.0.0",
    )


@app.get("/supported-types", response_model=SupportedTypesResponse)
async def get_supported_types():
    """Get list of supported file types."""
    extensions = get_supported_extensions()
    
    # Group by category
    categories: dict[str, list[str]] = {}
    for ext, cat in FILE_EXTENSION_MAP.items():
        cat_name = cat.value
        if cat_name not in categories:
            categories[cat_name] = []
        categories[cat_name].append(ext)
    
    return SupportedTypesResponse(
        extensions=extensions,
        categories=categories,
    )


@app.get("/vlm/health", response_model=VLMHealthResponse)
async def vlm_health_check():
    """
    Check VLM (Vision Language Model) health status.
    
    Use this endpoint to diagnose image captioning issues.
    Returns detailed information about MLX VLM availability,
    cached models, and configuration.
    """
    if not VLM_DIAGNOSTICS_AVAILABLE:
        return VLMHealthResponse(
            vlm_available=False,
            mlx_available=False,
            mlx_load_error="VLM diagnostics module not available",
            heif_support=False,
            cached_models=[],
            failed_models={},
            lock_available=True,
            config={},
        )
    
    health = check_vlm_health()
    
    return VLMHealthResponse(
        vlm_available=HAS_MLX,
        mlx_available=health.get("mlx_available", False),
        mlx_load_error=health.get("mlx_load_error") or MLX_LOAD_ERROR,
        heif_support=health.get("heif_support", False),
        cached_models=health.get("cached_models", []),
        failed_models=health.get("failed_models", {}),
        lock_available=health.get("lock_available", True),
        mlx_device=health.get("mlx_device"),
        mlx_device_error=health.get("mlx_device_error"),
        config={
            "VLM_MAX_RETRIES": VLM_MAX_RETRIES,
            "VLM_TIMEOUT": VLM_TIMEOUT,
            "IMAGE_CAPTIONING": os.getenv("IMAGE_CAPTIONING", "true"),
            "IMAGE_VLM_REPO": os.getenv("IMAGE_VLM_REPO", "mlx-community/SmolVLM-256M-Instruct-8bit"),
        },
    )


@app.post("/vlm/clear-cache", response_model=VLMClearCacheResponse)
async def vlm_clear_cache():
    """
    Clear VLM model cache.
    
    Use this endpoint to free GPU memory or reset after model loading failures.
    This forces models to be reloaded on the next request.
    """
    if not VLM_DIAGNOSTICS_AVAILABLE:
        return VLMClearCacheResponse(
            success=False,
            message="VLM diagnostics module not available",
        )
    
    try:
        clear_vlm_cache()
        return VLMClearCacheResponse(
            success=True,
            message="VLM cache cleared successfully",
        )
    except Exception as e:
        log.error(f"Error clearing VLM cache: {e}")
        return VLMClearCacheResponse(
            success=False,
            message=f"Error clearing cache: {str(e)}",
        )


PARSER_OUTPUT_DIR = Path("/tmp/parser_output")


@app.get("/images/{file_path:path}")
async def serve_extracted_image(file_path: str):
    """Serve an extracted image from the parser output directory.

    Images are saved during parsing and can be retrieved using the
    relative paths returned in the ``image_filenames`` response field.
    """
    full_path = PARSER_OUTPUT_DIR / file_path
    # Prevent path traversal
    try:
        full_path = full_path.resolve()
        if not str(full_path).startswith(str(PARSER_OUTPUT_DIR.resolve())):
            raise HTTPException(status_code=403, detail="Access denied")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid path")

    if not full_path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")

    return FileResponse(str(full_path), media_type="image/png")


@app.post("/parse", response_model=ParseResponse)
async def parse_single(file: UploadFile = File(...)):
    """
    Parse a single file.
    
    Supports all file types: text, code, spreadsheets, documents, images.
    Returns extracted text and chunks without embeddings.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required")
    
    try:
        file_bytes = await file.read()
        parser = get_parser()
        result = parser.parse_single(
            file_bytes=file_bytes,
            filename=file.filename,
            generate_embedding=False,
        )
        return parse_result_to_response(result)
    except Exception as e:
        log.error(f"Error parsing {file.filename}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/parse-batch", response_model=BatchParseResponse)
async def parse_batch(files: list[UploadFile] = File(...)):
    """
    Parse multiple files in parallel.
    
    This is the primary endpoint for batch processing datasets.
    All files are processed concurrently using a thread pool.
    Supports all file types.
    """
    start_time = time.time()
    
    # Collect all files
    file_data: list[tuple[bytes, str]] = []
    for file in files:
        if file.filename:
            file_bytes = await file.read()
            file_data.append((file_bytes, file.filename))
        else:
            log.warning("Skipping file with no filename")
    
    if not file_data:
        raise HTTPException(
            status_code=400,
            detail="No valid files provided"
        )
    
    try:
        parser = get_parser()
        results = parser.parse_batch(
            files=file_data,
            generate_embeddings=False,
        )
        
        total_time = time.time() - start_time
        successful = sum(1 for r in results if r.success)
        
        return BatchParseResponse(
            results=[parse_result_to_response(r) for r in results],
            processing_time_seconds=total_time,
            files_processed=len(file_data),
            files_successful=successful,
        )
    except Exception as e:
        log.error(f"Error in batch parse: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/parse-batch-stream")
async def parse_batch_stream(files: list[UploadFile] = File(...)):
    """
    Parse multiple files in parallel, streaming each result as NDJSON
    (one JSON object per line) as soon as each file completes.
    """
    # Collect all files upfront (required before we can start parsing)
    file_data: list[tuple[bytes, str]] = []
    for file in files:
        if file.filename:
            file_bytes = await file.read()
            file_data.append((file_bytes, file.filename))
        else:
            log.warning("Skipping file with no filename")

    if not file_data:
        raise HTTPException(status_code=400, detail="No valid files provided")

    def generate():
        parser = get_parser()
        for result in parser.parse_batch_stream(files=file_data, generate_embeddings=False):
            line = parse_result_to_response(result).model_dump_json()
            yield line + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/parse-and-embed", response_model=BatchParseWithEmbeddingResponse)
async def parse_and_embed(
    files: list[UploadFile] = File(...),
    generate_embeddings: bool = Query(default=True),
):
    """
    Parse files and optionally generate Ollama embeddings.
    
    Set generate_embeddings=true to get pre-computed embeddings.
    This requires PARSER_EMBEDS=true in the environment and Ollama to be running.
    """
    start_time = time.time()
    
    # Collect all files
    file_data: list[tuple[bytes, str]] = []
    for file in files:
        if file.filename:
            file_bytes = await file.read()
            file_data.append((file_bytes, file.filename))
        else:
            log.warning("Skipping file with no filename")
    
    if not file_data:
        raise HTTPException(
            status_code=400,
            detail="No valid files provided"
        )
    
    # Check if embeddings are enabled
    should_embed = generate_embeddings and PARSER_EMBEDS
    if generate_embeddings and not PARSER_EMBEDS:
        log.warning(
            "Embeddings requested but PARSER_EMBEDS is disabled. "
            "Set PARSER_EMBEDS=true to enable."
        )
    
    try:
        parser = get_parser()
        results = parser.parse_batch(
            files=file_data,
            generate_embeddings=should_embed,
        )
        
        total_time = time.time() - start_time
        successful = sum(1 for r in results if r.success)
        
        # Get embedding info if available
        model_id = None
        embedding_dim = None
        if should_embed and any(r.embedding for r in results):
            model_id = OLLAMA_EMBEDDING_MODEL
            first_embedding = next(
                (r.embedding for r in results if r.embedding),
                None
            )
            if first_embedding:
                embedding_dim = len(first_embedding)
        
        return BatchParseWithEmbeddingResponse(
            results=[parse_result_to_embedding_response(r) for r in results],
            model_id=model_id,
            embedding_dim=embedding_dim,
            processing_time_seconds=total_time,
            files_processed=len(file_data),
            files_successful=successful,
        )
    except Exception as e:
        log.error(f"Error in parse-and-embed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.on_event("startup")
async def startup_event():
    """Initialize resources on startup."""
    log.info("Universal File Parser Service starting up...")
    log.info(f"PARSER_EMBEDS: {PARSER_EMBEDS}")
    log.info(f"OLLAMA_BASE_URL: {OLLAMA_BASE_URL}")
    log.info(f"OLLAMA_EMBEDDING_MODEL: {OLLAMA_EMBEDDING_MODEL}")
    log.info(f"PDF_BATCH_WORKERS: {os.getenv('PDF_BATCH_WORKERS', '4')}")
    
    # List supported extensions
    extensions = get_supported_extensions()
    log.info(f"Supported file types: {len(extensions)} extensions")
    
    # Pre-initialize parser
    get_parser()
    
    # Check Ollama connection
    if PARSER_EMBEDS:
        if check_ollama_connection():
            log.info("Ollama connection: OK")
        else:
            log.warning("Ollama connection: FAILED - embeddings will not work")
    
    # Check VLM status for image captioning
    if VLM_DIAGNOSTICS_AVAILABLE:
        log.info(f"MLX VLM available: {HAS_MLX}")
        if HAS_MLX:
            log.info(f"VLM config: max_retries={VLM_MAX_RETRIES}, timeout={VLM_TIMEOUT}s")
            log.info(f"IMAGE_CAPTIONING: {os.getenv('IMAGE_CAPTIONING', 'true')}")
            log.info(f"IMAGE_VLM_REPO: {os.getenv('IMAGE_VLM_REPO', 'mlx-community/SmolVLM-256M-Instruct-8bit')}")
        else:
            log.warning(f"MLX VLM not available: {MLX_LOAD_ERROR}")
            log.warning("Image captioning will NOT work - images will have no text content")
    else:
        log.warning("VLM diagnostics module not available")
    
    # Check vision embedding availability
    if VISION_EMBED_AVAILABLE:
        log.info(f"Vision embedding model: {VISION_EMBED_MODEL} (dim={VISION_EMBED_DIM})")
    else:
        log.warning("Vision embedding (nomic-embed-vision) not available")

    log.info("Universal File Parser Service ready!")


# --- Vision Embedding Endpoints ---


class VisionEmbedResponse(BaseModel):
    """Response for single image embedding."""
    embedding: Optional[list[float]] = None
    model: str = ""
    dim: int = 0
    success: bool
    error: Optional[str] = None


class VisionEmbedBatchResponse(BaseModel):
    """Response for batch image embedding."""
    embeddings: list[Optional[list[float]]]
    model: str = ""
    dim: int = 0
    files_processed: int
    files_successful: int
    success: bool
    error: Optional[str] = None


@app.post("/embed-image", response_model=VisionEmbedResponse)
async def embed_image(file: UploadFile = File(...)):
    """Generate a 768-dim nomic-embed-vision embedding for a single image."""
    if not VISION_EMBED_AVAILABLE:
        return VisionEmbedResponse(
            success=False,
            error="Vision embedding model not available",
        )

    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required")

    try:
        from PIL import Image as PILImage
        import io

        file_bytes = await file.read()
        pil_image = PILImage.open(io.BytesIO(file_bytes)).convert("RGB")
        # Run blocking model inference in a thread to avoid freezing the event loop
        embedding = await asyncio.to_thread(get_image_embedding, pil_image)

        if embedding is None:
            return VisionEmbedResponse(
                success=False,
                error="Failed to generate embedding",
            )

        return VisionEmbedResponse(
            embedding=embedding,
            model=VISION_EMBED_MODEL,
            dim=len(embedding),
            success=True,
        )
    except Exception as e:
        log.error(f"Error embedding image {file.filename}: {e}")
        return VisionEmbedResponse(
            success=False,
            error=str(e),
        )


@app.post("/embed-image-batch", response_model=VisionEmbedBatchResponse)
async def embed_image_batch(files: list[UploadFile] = File(...)):
    """Generate 768-dim nomic-embed-vision embeddings for multiple images."""
    if not VISION_EMBED_AVAILABLE:
        return VisionEmbedBatchResponse(
            embeddings=[],
            files_processed=0,
            files_successful=0,
            success=False,
            error="Vision embedding model not available",
        )

    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    try:
        from PIL import Image as PILImage
        import io

        pil_images = []
        for file in files:
            if not file.filename:
                continue
            file_bytes = await file.read()
            pil_image = PILImage.open(io.BytesIO(file_bytes)).convert("RGB")
            pil_images.append(pil_image)

        if not pil_images:
            raise HTTPException(status_code=400, detail="No valid image files provided")

        # Run blocking model inference in a thread to avoid freezing the event loop
        embeddings = await asyncio.to_thread(get_image_embeddings_batch, pil_images)
        successful = sum(1 for e in embeddings if e is not None)

        return VisionEmbedBatchResponse(
            embeddings=embeddings,
            model=VISION_EMBED_MODEL,
            dim=VISION_EMBED_DIM,
            files_processed=len(pil_images),
            files_successful=successful,
            success=True,
        )
    except Exception as e:
        log.error(f"Error in batch image embedding: {e}")
        return VisionEmbedBatchResponse(
            embeddings=[],
            files_processed=0,
            files_successful=0,
            success=False,
            error=str(e),
        )


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup resources on shutdown."""
    log.info("Universal File Parser Service shutting down...")
    parser = get_parser()
    parser.shutdown()
    log.info("Universal File Parser Service shutdown complete")


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)

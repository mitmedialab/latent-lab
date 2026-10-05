"""
Handler for image files with MLX VLM captioning support.

Supports: .png, .jpeg, .jpg, .heic, .heif, .webp, .gif, .bmp, .tiff, .tif
Images are loaded as PIL Images and captioned using MLX VLM for text embedding.
HEIC/HEIF files are converted in-memory using pillow-heif.
"""

import gc
import logging
import os
import threading
import time
import traceback
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import sys
from typing import Optional

from PIL import Image

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig, get_extensions_for_category
from file_handlers.base import FileHandler, ParsedContent, ImageRecord, TextChunkRecord

log = logging.getLogger(__name__)


# ============================================================================
# Configuration from environment
# ============================================================================
VLM_MAX_RETRIES = int(os.getenv("VLM_MAX_RETRIES", "3"))
VLM_RETRY_DELAY = float(os.getenv("VLM_RETRY_DELAY", "1.0"))
VLM_TIMEOUT = int(os.getenv("VLM_TIMEOUT", "60"))
VLM_MAX_IMAGE_SIZE = int(os.getenv("VLM_MAX_IMAGE_SIZE", "1024"))  # Max dimension
VLM_MIN_IMAGE_SIZE = int(os.getenv("VLM_MIN_IMAGE_SIZE", "32"))   # Min dimension


# ============================================================================
# Error classification for smarter retry logic
# ============================================================================
class VLMErrorType(Enum):
    """Classification of VLM errors for targeted retry strategies."""
    MODEL_LOAD_FAILED = "model_load_failed"
    GPU_MEMORY_ERROR = "gpu_memory_error"
    IMAGE_PROCESSING_ERROR = "image_processing_error"
    EMPTY_OUTPUT = "empty_output"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


@dataclass
class VLMDiagnostics:
    """Diagnostic information for VLM captioning attempts."""
    filename: str
    image_size: tuple[int, int]
    image_mode: str
    file_size_bytes: int
    attempts: int = 0
    success: bool = False
    error_type: Optional[VLMErrorType] = None
    error_message: Optional[str] = None
    processing_time_seconds: float = 0.0
    caption_length: int = 0
    
    def to_dict(self) -> dict:
        return {
            "filename": self.filename,
            "image_size": self.image_size,
            "image_mode": self.image_mode,
            "file_size_bytes": self.file_size_bytes,
            "attempts": self.attempts,
            "success": self.success,
            "error_type": self.error_type.value if self.error_type else None,
            "error_message": self.error_message,
            "processing_time_seconds": self.processing_time_seconds,
            "caption_length": self.caption_length,
        }


def classify_error(error: Exception) -> VLMErrorType:
    """Classify an exception to determine retry strategy."""
    error_str = str(error).lower()
    error_type = type(error).__name__.lower()
    
    # GPU/Memory errors
    if any(term in error_str for term in ["memory", "oom", "cuda", "mps", "metal", "gpu"]):
        return VLMErrorType.GPU_MEMORY_ERROR
    
    # Model loading errors
    if any(term in error_str for term in ["model", "load", "download", "checkpoint", "weights"]):
        return VLMErrorType.MODEL_LOAD_FAILED
    
    # Image processing errors
    if any(term in error_str for term in ["image", "pil", "decode", "corrupt", "truncated"]):
        return VLMErrorType.IMAGE_PROCESSING_ERROR
    
    # Timeout errors
    if "timeout" in error_str or "timed out" in error_str:
        return VLMErrorType.TIMEOUT
    
    return VLMErrorType.UNKNOWN


def _sanitize_caption(text: str) -> str:
    """
    Sanitize caption text to prevent string processing issues.
    
    - Escapes or replaces problematic characters (quotes, backslashes)
    - Removes control characters
    - Normalizes whitespace
    
    Args:
        text: Raw caption text
        
    Returns:
        Sanitized text safe for string processing
    """
    import re

    if not text:
        return ""

    # Remove VLM stop tokens and artifacts
    text = re.sub(r'<\s*/?end_of_utterance\s*>', '', text)
    text = re.sub(r'<\s*end\s*_\s*of\s*_\s*utterance\s*>', '', text)

    # Replace problematic quote characters with safe alternatives
    text = text.replace('"', "'")
    
    # Escape backslashes that aren't already escaped
    text = text.replace("\\", "\\\\")
    
    # Remove control characters (except newlines and tabs)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    
    # Normalize multiple spaces/tabs to single space (preserve newlines)
    text = re.sub(r'[^\S\n]+', ' ', text)
    
    # Remove leading/trailing whitespace from each line
    lines = text.split('\n')
    lines = [line.strip() for line in lines]
    text = '\n'.join(lines)
    
    # Remove multiple consecutive newlines (keep max 2)
    text = re.sub(r'\n{3,}', '\n\n', text)
    
    return text.strip()


# ============================================================================
# HEIC/HEIF support
# ============================================================================
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    HAS_HEIF = True
    log.info("pillow-heif available for HEIC/HEIF support")
except ImportError:
    HAS_HEIF = False
    log.info("pillow-heif not available, HEIC/HEIF files will not be supported")


# ============================================================================
# MLX VLM support for image captioning
# ============================================================================
HAS_MLX = False
MLX_LOAD_ERROR: Optional[str] = None

try:
    from mlx_vlm import load, generate
    from mlx_vlm.prompt_utils import apply_chat_template
    from mlx_vlm.utils import load_config
    HAS_MLX = True
    log.info("MLX VLM available for image captioning")
except ImportError as e:
    MLX_LOAD_ERROR = str(e)
    log.warning(f"MLX VLM not available: {e}")
except Exception as e:
    MLX_LOAD_ERROR = str(e)
    log.error(f"Unexpected error loading MLX VLM: {e}")


# ============================================================================
# VLM Model Cache and Management
# ============================================================================
_VLM_CACHE: dict[str, tuple[object, object, object]] = {}
_VLM_LOAD_ERRORS: dict[str, str] = {}  # Track which models failed to load
_VLM_HEALTH_CHECK_TIME: dict[str, float] = {}  # Last successful use time

# Import shared lock from document_handler to prevent GPU race conditions
try:
    from file_handlers.document_handler import _MLX_VLM_LOCK
except ImportError:
    _MLX_VLM_LOCK = threading.Lock()
    log.warning("Could not import shared MLX lock from document_handler, using local lock")


def check_vlm_health() -> dict:
    """
    Check VLM system health and return diagnostic info.
    
    Returns:
        Dict with health status and diagnostics
    """
    health = {
        "mlx_available": HAS_MLX,
        "mlx_load_error": MLX_LOAD_ERROR,
        "heif_support": HAS_HEIF,
        "cached_models": list(_VLM_CACHE.keys()),
        "failed_models": dict(_VLM_LOAD_ERRORS),
        "lock_available": not _MLX_VLM_LOCK.locked(),
    }
    
    # Try to check GPU availability
    if HAS_MLX:
        try:
            import mlx.core as mx
            health["mlx_device"] = str(mx.default_device())
        except Exception as e:
            health["mlx_device_error"] = str(e)
    
    return health


def clear_vlm_cache():
    """Clear VLM model cache to free memory."""
    global _VLM_CACHE, _VLM_LOAD_ERRORS
    _VLM_CACHE.clear()
    _VLM_LOAD_ERRORS.clear()
    gc.collect()
    log.info("VLM cache cleared")


def get_vlm_model(repo_id: str, force_reload: bool = False):
    """
    Load and cache the VLM model with error handling.
    
    Args:
        repo_id: HuggingFace model repository ID
        force_reload: Force reload even if cached
        
    Returns:
        Tuple of (model, processor, config)
        
    Raises:
        RuntimeError: If model cannot be loaded
    """
    if not HAS_MLX:
        raise RuntimeError(f"MLX VLM not available: {MLX_LOAD_ERROR}")
    
    # Check if this model previously failed to load
    if repo_id in _VLM_LOAD_ERRORS and not force_reload:
        raise RuntimeError(f"Model {repo_id} previously failed to load: {_VLM_LOAD_ERRORS[repo_id]}")
    
    if repo_id in _VLM_CACHE and not force_reload:
        _VLM_HEALTH_CHECK_TIME[repo_id] = time.time()
        return _VLM_CACHE[repo_id]
    
    log.info(f"Loading VLM model: {repo_id}")
    start_time = time.time()
    
    try:
        model, processor = load(repo_id)
        config = load_config(repo_id)
        
        _VLM_CACHE[repo_id] = (model, processor, config)
        _VLM_HEALTH_CHECK_TIME[repo_id] = time.time()
        
        # Clear any previous error
        _VLM_LOAD_ERRORS.pop(repo_id, None)
        
        load_time = time.time() - start_time
        log.info(f"VLM model {repo_id} loaded successfully in {load_time:.2f}s")
        
        return _VLM_CACHE[repo_id]
        
    except Exception as e:
        error_msg = f"Failed to load VLM model {repo_id}: {e}"
        _VLM_LOAD_ERRORS[repo_id] = error_msg
        log.error(error_msg)
        log.error(traceback.format_exc())
        raise RuntimeError(error_msg) from e


def preprocess_image_for_vlm(
    pil_image: Image.Image,
    max_size: int = VLM_MAX_IMAGE_SIZE,
    min_size: int = VLM_MIN_IMAGE_SIZE,
) -> Image.Image:
    """
    Preprocess image to optimal size for VLM processing.
    
    - Resizes large images to prevent GPU memory issues
    - Ensures minimum size for quality captions
    - Converts to RGB mode
    
    Args:
        pil_image: Original PIL image
        max_size: Maximum dimension (width or height)
        min_size: Minimum dimension
        
    Returns:
        Preprocessed PIL image
    """
    img = pil_image
    w, h = img.size
    
    # Convert to RGB if needed
    if img.mode not in ("RGB",):
        if img.mode == "RGBA":
            background = Image.new("RGB", img.size, (255, 255, 255))
            background.paste(img, mask=img.split()[3])
            img = background
        else:
            img = img.convert("RGB")
    
    # Resize if too large (to prevent GPU memory issues)
    if w > max_size or h > max_size:
        ratio = max_size / max(w, h)
        new_size = (int(w * ratio), int(h * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        log.debug(f"Resized image from {w}x{h} to {img.size[0]}x{img.size[1]} for VLM")
    
    # Upscale if too small (very small images produce poor captions)
    elif w < min_size and h < min_size:
        ratio = min_size / min(w, h)
        new_size = (int(w * ratio), int(h * ratio))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
        log.debug(f"Upscaled image from {w}x{h} to {img.size[0]}x{img.size[1]} for VLM")
    
    return img


def generate_image_caption(
    pil_image: Image.Image,
    vlm_repo_id: str = "mlx-community/SmolVLM-256M-Instruct-8bit",
    prompt: str = "Describe this image in detail. Include the main subjects, colors, composition, and any text visible in the image.",
    max_tokens: int = 256,
    source_filename: str = "unknown",
    max_retries: int = None,
    retry_delay: float = None,
) -> tuple[str, VLMDiagnostics]:
    """
    Generate a caption for an image using MLX VLM with robust error handling.
    
    Args:
        pil_image: PIL Image to caption
        vlm_repo_id: HuggingFace repo ID for the VLM model
        prompt: Prompt for the VLM
        max_tokens: Maximum tokens to generate
        source_filename: Name of the source file (for logging)
        max_retries: Number of retries on failure (default from env)
        retry_delay: Initial delay between retries in seconds (default from env)
        
    Returns:
        Tuple of (caption string, diagnostics)
    """
    max_retries = max_retries if max_retries is not None else VLM_MAX_RETRIES
    retry_delay = retry_delay if retry_delay is not None else VLM_RETRY_DELAY
    
    start_time = time.time()
    w, h = pil_image.size
    
    # Initialize diagnostics
    diagnostics = VLMDiagnostics(
        filename=source_filename,
        image_size=(w, h),
        image_mode=pil_image.mode,
        file_size_bytes=0,  # Will be set by caller if available
    )
    
    # Check if MLX is available
    if not HAS_MLX:
        diagnostics.error_type = VLMErrorType.MODEL_LOAD_FAILED
        diagnostics.error_message = f"MLX VLM not available: {MLX_LOAD_ERROR}"
        log.error(f"[{source_filename}] {diagnostics.error_message}")
        return "", diagnostics
    
    log.info(f"[{source_filename}] Starting VLM caption generation ({w}x{h}, mode={pil_image.mode})")
    
    last_error: Optional[Exception] = None
    last_error_type: Optional[VLMErrorType] = None
    current_delay = retry_delay
    processed_image = None
    
    for attempt in range(max_retries + 1):
        diagnostics.attempts = attempt + 1
        
        try:
            # Load model (with caching)
            model, processor, config = get_vlm_model(vlm_repo_id)
            
            # Preprocess image (resize if needed to prevent memory issues)
            # On retry, try more aggressive resizing
            resize_factor = 1.0 if attempt == 0 else (0.75 ** attempt)
            effective_max_size = int(VLM_MAX_IMAGE_SIZE * resize_factor)
            
            if attempt > 0:
                log.info(f"[{source_filename}] Retry {attempt}: reducing max image size to {effective_max_size}")
            
            processed_image = preprocess_image_for_vlm(
                pil_image, 
                max_size=effective_max_size,
            )
            
            # Apply chat template
            formatted_prompt = apply_chat_template(
                processor,
                config,
                prompt,
                num_images=1,
            )
            
            log.debug(f"[{source_filename}] VLM generate attempt {attempt + 1}/{max_retries + 1}")
            
            # Serialize GPU operations to prevent Metal command buffer race conditions
            lock_wait_start = time.time()
            acquired = _MLX_VLM_LOCK.acquire(timeout=VLM_TIMEOUT)
            lock_wait_time = time.time() - lock_wait_start
            
            if not acquired:
                raise TimeoutError(f"Failed to acquire VLM lock after {VLM_TIMEOUT}s (other operation in progress)")
            
            if lock_wait_time > 5:
                log.warning(f"[{source_filename}] Waited {lock_wait_time:.1f}s for VLM lock")
            
            try:
                output = generate(
                    model,
                    processor,
                    formatted_prompt,
                    [processed_image],
                    verbose=False,
                    max_tokens=max_tokens,
                    temp=0.0,
                )
            finally:
                _MLX_VLM_LOCK.release()
            
            # Handle GenerationResult, dict, or string outputs
            if hasattr(output, 'text') and output.text:
                caption = output.text
            elif isinstance(output, dict):
                caption = output.get("text") or output.get("generated_text") or ""
            elif isinstance(output, str):
                caption = output
            else:
                caption = str(output) if output else ""
            
            caption = caption.strip()
            
            # Sanitize caption to prevent string processing issues
            caption = _sanitize_caption(caption)
            
            # Check for valid caption
            if caption and len(caption) > 5:  # Minimum viable caption
                diagnostics.success = True
                diagnostics.caption_length = len(caption)
                diagnostics.processing_time_seconds = time.time() - start_time
                
                log.info(
                    f"[{source_filename}] Caption generated successfully "
                    f"({len(caption)} chars, {diagnostics.processing_time_seconds:.2f}s, "
                    f"attempt {attempt + 1})"
                )
                return caption, diagnostics
            else:
                # Empty or too short caption
                last_error_type = VLMErrorType.EMPTY_OUTPUT
                last_error = ValueError(f"VLM returned empty or too short caption: '{caption}'")
                log.warning(f"[{source_filename}] VLM returned empty/short caption on attempt {attempt + 1}")
            
        except TimeoutError as e:
            last_error = e
            last_error_type = VLMErrorType.TIMEOUT
            log.warning(f"[{source_filename}] Timeout on attempt {attempt + 1}: {e}")
            
        except RuntimeError as e:
            last_error = e
            last_error_type = classify_error(e)
            log.warning(f"[{source_filename}] Runtime error on attempt {attempt + 1}: {e}")
            
            # If model failed to load, don't retry
            if last_error_type == VLMErrorType.MODEL_LOAD_FAILED:
                log.error(f"[{source_filename}] Model load failed, not retrying")
                break
                
        except Exception as e:
            last_error = e
            last_error_type = classify_error(e)
            log.warning(
                f"[{source_filename}] Caption generation attempt {attempt + 1} failed "
                f"({last_error_type.value}): {e}"
            )
            log.debug(traceback.format_exc())
        
        # Retry logic
        if attempt < max_retries:
            # Adaptive retry strategy based on error type
            if last_error_type == VLMErrorType.GPU_MEMORY_ERROR:
                # Clear cache and force garbage collection before retry
                log.info(f"[{source_filename}] GPU memory error - clearing cache before retry")
                gc.collect()
                current_delay = retry_delay * 2  # Longer delay for memory recovery
                
            elif last_error_type == VLMErrorType.TIMEOUT:
                # For timeout, just wait and retry
                current_delay = retry_delay
                
            elif last_error_type == VLMErrorType.EMPTY_OUTPUT:
                # For empty output, try with different prompt or settings
                current_delay = retry_delay * 0.5  # Shorter delay
                
            else:
                current_delay = retry_delay * (2 ** attempt)  # Exponential backoff
            
            log.info(f"[{source_filename}] Retrying in {current_delay:.1f}s...")
            time.sleep(current_delay)
    
    # All retries exhausted
    diagnostics.error_type = last_error_type
    diagnostics.error_message = str(last_error) if last_error else "Unknown error"
    diagnostics.processing_time_seconds = time.time() - start_time
    
    log.error(
        f"[{source_filename}] Failed to generate caption after {max_retries + 1} attempts. "
        f"Error type: {last_error_type.value if last_error_type else 'unknown'}, "
        f"Last error: {last_error}"
    )
    
    return "", diagnostics


class ImageHandler(FileHandler):
    """
    Handler for image files with VLM captioning support.
    
    This handler loads images and generates text descriptions using MLX VLM,
    making images searchable and embeddable alongside text content.
    
    Features:
    - Loads common image formats including HEIC/HEIF
    - Generates detailed captions using MLX VLM (SmolVLM by default)
    - Returns caption as text content for embedding
    - Robust error handling with automatic retries
    - Image preprocessing for optimal VLM performance
    - Detailed diagnostics for troubleshooting
    """
    
    # Default VLM settings
    DEFAULT_VLM_REPO = "mlx-community/SmolVLM-256M-Instruct-8bit"
    DEFAULT_CAPTION_PROMPT = (
        "Summarize what this image communicates in 2-3 sentences. Do NOT start "
        "with 'This image shows' or 'The image is'. Instead, directly state the "
        "content: what data is plotted, what concepts are illustrated, what "
        "relationships are shown, what the axes or labels represent. Write as "
        "factual notes, not as a description of a picture."
    )
    
    def __init__(self, config: ProcessingConfig | None = None):
        super().__init__(config)
        self._extensions = get_extensions_for_category(FileCategory.IMAGE)
        
        # VLM configuration from environment or config
        self.vlm_repo_id = os.getenv("IMAGE_VLM_REPO", self.DEFAULT_VLM_REPO)
        self.caption_prompt = os.getenv("IMAGE_CAPTION_PROMPT", self.DEFAULT_CAPTION_PROMPT)
        self.enable_captioning = os.getenv("IMAGE_CAPTIONING", "true").lower() == "true"
        
        # Log configuration on init
        log.info(
            f"ImageHandler initialized: captioning={'enabled' if self.enable_captioning else 'disabled'}, "
            f"vlm_repo={self.vlm_repo_id}, mlx_available={HAS_MLX}"
        )
    
    @property
    def supported_extensions(self) -> list[str]:
        # Filter out HEIC if not supported
        extensions = self._extensions.copy()
        if not HAS_HEIF:
            extensions = [e for e in extensions if e not in {".heic", ".heif"}]
        return extensions
    
    @property
    def file_category(self) -> FileCategory:
        return FileCategory.IMAGE
    
    def parse(
        self, 
        file_path: str | Path, 
        output_dir: str | Path | None = None,
    ) -> ParsedContent:
        """
        Parse an image file, generate caption, and return structured content.
        
        Args:
            file_path: Path to the image file
            output_dir: Optional directory to save converted images
            
        Returns:
            ParsedContent with image and generated caption as text
        """
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        
        ext = file_path.suffix.lower()
        
        # Check HEIC support
        if ext in {".heic", ".heif"} and not HAS_HEIF:
            raise ImportError(
                f"HEIC/HEIF support requires pillow-heif. "
                f"Install with: pip install pillow-heif"
            )
        
        if not self.can_handle(file_path):
            raise ValueError(f"Unsupported file type: {ext}")
        
        log.info(f"Processing image file: {file_path}")
        
        # Load and process the image
        pil_image, metadata = self._load_image(file_path, output_dir)
        
        # Generate caption using VLM
        caption = ""
        diagnostics = None
        
        if self.enable_captioning:
            if HAS_MLX:
                log.info(f"[{file_path.name}] Generating caption using {self.vlm_repo_id}")
                
                caption, diagnostics = generate_image_caption(
                    pil_image=pil_image,
                    vlm_repo_id=self.vlm_repo_id,
                    prompt=self.caption_prompt,
                    source_filename=file_path.name,
                )
                
                # Update diagnostics with file size
                if diagnostics:
                    diagnostics.file_size_bytes = metadata.get("file_size_bytes", 0)
                
                if caption:
                    log.info(f"[{file_path.name}] Generated caption ({len(caption)} chars): {caption[:100]}...")
                    metadata["caption"] = caption
                    metadata["vlm_model"] = self.vlm_repo_id
                    metadata["captioning_success"] = True
                else:
                    log.warning(
                        f"[{file_path.name}] Failed to generate caption. "
                        f"Error: {diagnostics.error_message if diagnostics else 'unknown'}"
                    )
                    metadata["captioning_success"] = False
                    metadata["captioning_error"] = diagnostics.error_message if diagnostics else "unknown"
                    
                # Store diagnostics for debugging
                if diagnostics:
                    metadata["vlm_diagnostics"] = diagnostics.to_dict()
                    
            else:
                log.warning(
                    f"[{file_path.name}] MLX VLM not available - image will have no text content. "
                    f"MLX error: {MLX_LOAD_ERROR}"
                )
                metadata["captioning_success"] = False
                metadata["captioning_error"] = f"MLX not available: {MLX_LOAD_ERROR}"
        else:
            log.info(f"[{file_path.name}] Captioning disabled (IMAGE_CAPTIONING=false)")
            metadata["captioning_success"] = False
            metadata["captioning_error"] = "Captioning disabled"
        
        # Create image record with caption
        image_record = ImageRecord(
            id=0,
            image=pil_image,
            image_path=file_path,
            caption=caption or None,
            source_file=file_path.name,
            metadata=metadata,
        )
        
        # Create text chunk from caption for embedding
        text_chunks = []
        if caption:
            # Create a rich text representation for embedding
            text_content = f"Image: {file_path.name}\n\nDescription: {caption}"
            text_chunks.append(TextChunkRecord(
                id=0,
                text=text_content,
                raw_text=caption,
                source_file=file_path.name,
                page_numbers=None,
                title=f"Image: {file_path.name}",
            ))
        
        log.info(
            f"[{file_path.name}] Processing complete: "
            f"size={pil_image.size[0]}x{pil_image.size[1]}, "
            f"caption={bool(caption)} ({len(caption) if caption else 0} chars)"
        )
        
        return ParsedContent(
            source_file=str(file_path),
            file_category=FileCategory.IMAGE,
            text_content=caption or None,
            text_chunks=text_chunks,
            images=[image_record],
            metadata=metadata,
        )
    
    def _load_image(
        self,
        file_path: Path,
        output_dir: Path | None = None,
    ) -> tuple[Image.Image, dict]:
        """
        Load an image file and convert to RGB format.
        
        HEIC/HEIF files are automatically converted.
        
        Args:
            file_path: Path to the image file
            output_dir: Optional directory to save converted images
            
        Returns:
            Tuple of (PIL Image in RGB, metadata dict)
        """
        ext = file_path.suffix.lower()
        original_format = ext.lstrip(".")
        was_converted = False
        load_error = None
        
        # Load the image with error handling
        try:
            img = Image.open(file_path)
            
            # Force load to detect corrupt images early
            img.load()
            
            # Get original image info before conversion
            original_mode = img.mode
            original_size = img.size
            
            # Convert to RGB if necessary (handles RGBA, P, L, etc.)
            if img.mode not in ("RGB", "L"):
                if img.mode == "RGBA":
                    # Handle transparency by compositing on white background
                    background = Image.new("RGB", img.size, (255, 255, 255))
                    background.paste(img, mask=img.split()[3])
                    img = background
                    was_converted = True
                elif img.mode == "P":
                    # Palette mode
                    img = img.convert("RGB")
                    was_converted = True
                elif img.mode == "LA":
                    # Grayscale with alpha
                    img = img.convert("RGB")
                    was_converted = True
                elif img.mode == "CMYK":
                    # CMYK mode
                    img = img.convert("RGB")
                    was_converted = True
                else:
                    img = img.convert("RGB")
                    was_converted = True
            
            # For HEIC specifically, we mark as converted
            if ext in {".heic", ".heif"}:
                was_converted = True
            
            # Optionally save converted image
            saved_path = None
            if output_dir and was_converted and ext in {".heic", ".heif"}:
                output_dir = Path(output_dir)
                output_dir.mkdir(parents=True, exist_ok=True)
                saved_path = output_dir / f"{file_path.stem}.png"
                img.save(saved_path, "PNG")
                log.info(f"Saved converted image to: {saved_path}")
            
            metadata = {
                "file_extension": ext,
                "original_format": original_format,
                "original_mode": original_mode,
                "original_size": original_size,
                "final_size": img.size,
                "final_mode": img.mode,
                "was_converted": was_converted,
                "file_size_bytes": file_path.stat().st_size,
                "load_success": True,
            }
            
            if saved_path:
                metadata["converted_path"] = str(saved_path)
            
            return img, metadata
            
        except Exception as e:
            load_error = str(e)
            log.error(f"Failed to load image {file_path}: {e}")
            log.debug(traceback.format_exc())
            
            # Try fallback loading methods
            try:
                log.info(f"Attempting fallback image load for {file_path}")
                img = Image.open(file_path)
                img = img.convert("RGB")
                
                metadata = {
                    "file_extension": ext,
                    "original_format": original_format,
                    "original_mode": "unknown",
                    "original_size": img.size,
                    "final_size": img.size,
                    "final_mode": img.mode,
                    "was_converted": True,
                    "file_size_bytes": file_path.stat().st_size,
                    "load_success": True,
                    "load_fallback_used": True,
                    "original_load_error": load_error,
                }
                
                log.info(f"Fallback image load successful for {file_path}")
                return img, metadata
                
            except Exception as fallback_error:
                log.error(f"Fallback image load also failed for {file_path}: {fallback_error}")
                raise RuntimeError(
                    f"Failed to load image {file_path}. "
                    f"Original error: {load_error}. "
                    f"Fallback error: {fallback_error}"
                ) from e
    
    def load_images_batch(
        self,
        file_paths: list[Path],
        output_dir: Path | None = None,
    ) -> list[tuple[Image.Image, dict]]:
        """
        Load multiple images efficiently.
        
        Args:
            file_paths: List of image file paths
            output_dir: Optional directory for converted images
            
        Returns:
            List of (PIL Image, metadata) tuples
        """
        results: list[tuple[Image.Image, dict]] = []
        
        for path in file_paths:
            try:
                img, metadata = self._load_image(path, output_dir)
                results.append((img, metadata))
            except Exception as e:
                log.error(f"Failed to load {path}: {e}")
                continue
        
        return results
    
    @staticmethod
    def get_image_info(file_path: str | Path) -> dict:
        """
        Get image information without fully loading the image.
        
        Args:
            file_path: Path to the image file
            
        Returns:
            Dictionary with image information
        """
        file_path = Path(file_path)
        
        try:
            with Image.open(file_path) as img:
                return {
                    "width": img.size[0],
                    "height": img.size[1],
                    "mode": img.mode,
                    "format": img.format,
                    "file_size_bytes": file_path.stat().st_size,
                }
        except Exception as e:
            return {
                "error": str(e),
                "file_size_bytes": file_path.stat().st_size if file_path.exists() else 0,
            }
    
    @staticmethod
    def is_vlm_available() -> bool:
        """Check if VLM captioning is available."""
        return HAS_MLX
    
    @staticmethod
    def get_vlm_health() -> dict:
        """Get VLM system health status."""
        return check_vlm_health()
    
    @staticmethod
    def clear_cache():
        """Clear VLM model cache."""
        clear_vlm_cache()

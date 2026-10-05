"""
Handler for document files using Docling.

Supports: .pdf, .docx, .doc, .pptx, .ppt
These files are processed through Docling to extract text, structure, and images.
"""

import logging
import os
import threading
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
import sys
import time
from typing import Any

from PIL import Image

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig, get_extensions_for_category
from file_handlers.base import FileHandler, ParsedContent, TextChunkRecord, ImageRecord

log = logging.getLogger(__name__)


@contextmanager
def timer(name: str):
    """Context manager to time a block of code."""
    start = time.time()
    yield
    end = time.time()
    log.info(f"Timer [{name}]: {end - start:.4f}s")


# MLX VLM support (imported from existing parse_pdf.py functionality)
try:
    from mlx_vlm import load, generate
    from mlx_vlm.prompt_utils import apply_chat_template
    from mlx_vlm.utils import load_config

    log.info("MLX Library available")
    HAS_MLX = True
except Exception as e:
    log.info(f"MLX library not available: {e}")
    HAS_MLX = False


_MLX_VLM_CACHE: dict[str, tuple[object, object, object]] = {}

# Lock to serialize MLX VLM GPU operations - prevents Metal command buffer race conditions
_MLX_VLM_LOCK = threading.Lock()


def get_mlx_vlm(vlm_repo_id: str):
    """Load + cache the MLX VLM once per process."""
    if vlm_repo_id not in _MLX_VLM_CACHE:
        log.info(f"Loading MLX VLM model into cache: {vlm_repo_id}")
        model, processor = load(vlm_repo_id)
        config = load_config(vlm_repo_id)
        _MLX_VLM_CACHE[vlm_repo_id] = (model, processor, config)
    return _MLX_VLM_CACHE[vlm_repo_id]


# Tokenizer caching for chunking
CHUNK_TOKENIZER_ID = "bert-base-uncased"


@lru_cache(maxsize=1)
def get_hf_tokenizer():
    """Load and cache the HuggingFace tokenizer for chunking."""
    from transformers import AutoTokenizer
    log.info(f"Loading HuggingFace tokenizer for chunking: {CHUNK_TOKENIZER_ID}")
    return AutoTokenizer.from_pretrained(CHUNK_TOKENIZER_ID)


@lru_cache(maxsize=4)
def get_chunker(max_chunk_tokens: int):
    """Construct and cache a HybridChunker keyed by max_chunk_tokens."""
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
    
    hf_tokenizer = get_hf_tokenizer()
    dl_tokenizer = HuggingFaceTokenizer(
        tokenizer=hf_tokenizer,
        max_tokens=max_chunk_tokens,
    )
    return HybridChunker(tokenizer=dl_tokenizer)


def _sanitize_text(text: str) -> str:
    """
    Sanitize text to prevent string processing issues.
    
    - Escapes or replaces problematic characters (quotes, backslashes)
    - Removes control characters
    - Normalizes whitespace
    
    Args:
        text: Raw text string
        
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
    # Double quotes -> single quotes (or escaped)
    text = text.replace('"', "'")

    # Escape backslashes that aren't already escaped
    text = text.replace("\\", "\\\\")
    # Keep \n (newline) and \t (tab), remove other control chars
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    
    # Normalize multiple spaces/tabs to single space (but preserve newlines)
    text = re.sub(r'[^\S\n]+', ' ', text)
    
    # Remove leading/trailing whitespace from each line
    lines = text.split('\n')
    lines = [line.strip() for line in lines]
    text = '\n'.join(lines)
    
    # Remove multiple consecutive newlines (keep max 2)
    text = re.sub(r'\n{3,}', '\n\n', text)
    
    return text.strip()


def _build_combined_content(
    text_chunks: list,
    image_records: list,
    pictures: list,
) -> str:
    """
    Build combined text_content with [TEXT]/[IMAGE] markers, interleaved by page.
    
    Args:
        text_chunks: List of TextChunkRecord objects with page_numbers
        image_records: List of ImageRecord objects with metadata containing vlm_descriptions
        pictures: List of Docling picture items for page info (via prov[0].page_no)
        
    Returns:
        Combined string with [TEXT] and [IMAGE] markers, sorted by page number
    """
    # Create list of (page_no, type, content) tuples
    content_items = []
    
    # Add text chunks (sanitized)
    for chunk in text_chunks:
        page = chunk.page_numbers[0] if chunk.page_numbers else 0
        sanitized_text = _sanitize_text(chunk.text)
        if sanitized_text:
            content_items.append((page, "text", sanitized_text))
    
    # Add image captions (get page from corresponding picture's prov)
    for idx, img_rec in enumerate(image_records):
        # Get page number from picture's provenance
        page = 0
        if idx < len(pictures) and hasattr(pictures[idx], 'prov') and pictures[idx].prov:
            page = pictures[idx].prov[0].page_no
        
        # Get caption text (VLM description or native caption) - sanitized
        vlm_descs = img_rec.metadata.get("vlm_descriptions", []) if img_rec.metadata else []
        caption = " ".join(vlm_descs) if vlm_descs else (img_rec.caption or "")
        caption = _sanitize_text(caption)
        
        if caption:
            content_items.append((page, "image", caption))
    
    # Sort by page number (stable sort preserves order within same page)
    content_items.sort(key=lambda x: x[0])
    
    # Build marked content
    parts = []
    for page, content_type, content in content_items:
        if content_type == "text":
            parts.append(f"[TEXT]\n{content}\n[TEXT]")
        else:
            parts.append(f"[IMAGE]\n{content}\n[IMAGE]")
    
    return "\n\n".join(parts)


def _has_pdf_metadata_leak(text: str) -> bool:
    """
    Detect if extracted text contains raw PDF internal metadata instead of
    actual document content.  This happens when pypdfium2 fails to decode
    embedded fonts (e.g. LaTeX Computer Modern subsets) and dumps the raw
    font dictionary objects as text.
    """
    import re
    # PDF structural tokens that should never appear in real document text
    markers = [r"/BaseFont", r"/Encoding", r"/Differences", r"/Type1", r"/FontDescriptor"]
    hits = sum(1 for m in markers if re.search(m, text))
    return hits >= 2


def _extract_text_with_pymupdf(path: str) -> list["TextChunkRecord"]:
    """
    Fallback text extraction using PyMuPDF when pypdfium2 produces garbled
    output (e.g. raw font metadata for LaTeX PDFs with subset-embedded fonts).
    Returns a list of TextChunkRecord, one per page.

    PyMuPDF is AGPL-3.0 and optional (see README, "Licensing: PyMuPDF"):
    without it this returns no chunks and the caller keeps the first pass.
    """
    try:
        import fitz  # PyMuPDF
    except Exception as e:
        log.warning(f"PyMuPDF not available for fallback extraction: {e}")
        return []

    chunks: list[TextChunkRecord] = []
    try:
        with fitz.open(path) as doc:
            for page_num, page in enumerate(doc, start=1):
                text = (page.get_text("text") or "").strip()
                if text:
                    chunks.append(TextChunkRecord(
                        id=page_num - 1,
                        text=text,
                        raw_text=text,
                        source_file=Path(path).name,
                        page_numbers=[page_num],
                        title=None,
                    ))
    except Exception as e:
        log.error(f"PyMuPDF fallback extraction failed for '{path}': {e}")
    return chunks


def is_mostly_image_pdf(path: str, min_chars: int = 500) -> bool:
    """
    Heuristic preflight check for scanned/image-heavy PDFs using PyMuPDF.
    
    Returns True if the PDF has very little extractable text.
    """
    try:
        import fitz  # PyMuPDF
    except Exception as e:
        log.warning(f"PyMuPDF not available for preflight check: {e}")
        return False

    total_chars = 0
    try:
        with fitz.open(path) as doc:
            for page in doc:
                text = page.get_text("text") or ""
                total_chars += len(text)
                if total_chars >= min_chars:
                    break
    except Exception as e:
        log.warning(f"Error during PDF preflight: {e}")
        return False

    is_mostly_image = total_chars < min_chars
    log.info(f"PDF preflight '{path}': chars={total_chars}, mostly_image={is_mostly_image}")
    return is_mostly_image


# Import Docling's annotation type for VLM descriptions
try:
    from docling_core.types.doc.document import PictureDescriptionData
    HAS_PICTURE_DESCRIPTION = True
except ImportError:
    HAS_PICTURE_DESCRIPTION = False
    log.warning("PictureDescriptionData not available, VLM annotations may not work correctly")


class DocumentHandler(FileHandler):
    """
    Handler for document files (PDF, DOCX, PPTX) using Docling.
    
    This handler uses the Docling library to process documents,
    extracting text structure and images. It supports MLX VLM
    for generating image descriptions.
    """
    
    def __init__(self, config: ProcessingConfig | None = None):
        super().__init__(config)
        self._extensions = get_extensions_for_category(FileCategory.DOCUMENT)
    
    @property
    def supported_extensions(self) -> list[str]:
        return self._extensions
    
    @property
    def file_category(self) -> FileCategory:
        return FileCategory.DOCUMENT
    
    def parse(
        self, 
        file_path: str | Path, 
        output_dir: str | Path | None = None,
    ) -> ParsedContent:
        """
        Parse a document file using Docling.
        
        Args:
            file_path: Path to the document file
            output_dir: Directory for output artifacts (markdown, images)
            
        Returns:
            ParsedContent with text chunks and images
        """
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        
        if not self.can_handle(file_path):
            raise ValueError(f"Unsupported file type: {file_path.suffix}")
        
        output_dir = Path(output_dir or self.config.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        
        log.info(f"Processing document file: {file_path}")
        
        ext = file_path.suffix.lower()
        
        # Run Docling conversion
        result = self._run_docling(file_path, output_dir)
        
        log.info(f"Created {len(result['text_chunks'])} text chunks and found {len(result['images'])} images")
        
        return ParsedContent(
            source_file=str(file_path),
            file_category=FileCategory.DOCUMENT,
            text_content=result["text_content"],  # Combined text with [TEXT]/[IMAGE] markers
            text_chunks=result["text_chunks"],
            images=result["images"],
            markdown_path=result["markdown_path"],
            images_dir=result["images_dir"],
            metadata={
                "file_extension": ext,
                "file_size_bytes": file_path.stat().st_size,
            },
        )
    
    def _run_docling(
        self,
        input_path: Path,
        output_dir: Path,
    ) -> dict[str, Any]:
        """
        Run the Docling conversion pipeline.
        
        Args:
            input_path: Path to the document
            output_dir: Output directory for artifacts
            
        Returns:
            Dictionary with markdown_path, images_dir, text_chunks, images
        """
        from docling_core.types.doc import ImageRefMode
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.datamodel.pipeline_options import PictureDescriptionVlmOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        
        ext = input_path.suffix.lower()
        doc_name = input_path.stem
        
        # Determine input format
        input_format_map = {
            ".pdf": InputFormat.PDF,
            ".docx": InputFormat.DOCX,
            ".doc": InputFormat.DOCX,  # Try DOCX format for .doc
            ".pptx": InputFormat.PPTX,
            ".ppt": InputFormat.PPTX,  # Try PPTX format for .ppt
        }
        
        input_format = input_format_map.get(ext, InputFormat.PDF)
        
        # Check if PDF is mostly images (only for PDFs)
        should_generate_images = False
        if ext == ".pdf":
            with timer("Preflight Check"):
                should_generate_images = is_mostly_image_pdf(str(input_path), min_chars=500)
        
        # Picture-description (image captioning) is gated by IMAGE_CAPTIONING,
        # the same master switch the image handler honors. In cloud it defaults
        # to false: the docling VLM (SmolVLM-256M) runs on CPU per embedded
        # image and is prohibitively slow at scale, so leaving it on makes every
        # figure-bearing PDF blow the per-file parse deadline. Without this gate
        # the env var had no effect on the PDF path and captioning could not be
        # turned off.
        captioning_enabled = os.getenv("IMAGE_CAPTIONING", "true").lower() == "true"
        use_vlm = self.config.use_vlm_for_pictures and captioning_enabled
        if self.config.use_vlm_for_pictures and not captioning_enabled:
            log.info("Picture description disabled (IMAGE_CAPTIONING=false)")

        # Determine if using MLX VLM
        use_mlx = False
        if use_vlm and "mlx" in self.config.vlm_repo_id.lower():
            if HAS_MLX:
                use_mlx = True
            else:
                log.warning("MLX model requested but not available")
        
        def _run_conversion(enable_images: bool) -> dict[str, Any]:
            """Run conversion with specific settings."""

            # Device autodetect (no hardcoded MPS — MPS is macOS-only and
            # absent on Linux/GCP). AUTO lets docling pick CUDA → MPS → CPU
            # at runtime, so the same image runs on a GPU node or a CPU
            # node. Override with OCR_ACCELERATOR_DEVICE=cpu|cuda|mps|auto.
            _device_map = {
                "auto": AcceleratorDevice.AUTO,
                "cpu": AcceleratorDevice.CPU,
                "cuda": AcceleratorDevice.CUDA,
                "mps": AcceleratorDevice.MPS,
            }
            _device = _device_map.get(
                os.getenv("OCR_ACCELERATOR_DEVICE", "auto").strip().lower(),
                AcceleratorDevice.AUTO,
            )
            accelerator_options = AcceleratorOptions(device=_device)
            
            pipeline_options = PdfPipelineOptions()
            pipeline_options.images_scale = self.config.image_resolution_scale
            pipeline_options.generate_page_images = enable_images
            pipeline_options.generate_picture_images = True
            pipeline_options.accelerator_options = accelerator_options
            
            # Enable OCR for image-heavy documents
            if hasattr(pipeline_options, "do_ocr"):
                pipeline_options.do_ocr = enable_images
            if hasattr(pipeline_options, "force_full_page_ocr"):
                pipeline_options.force_full_page_ocr = enable_images
            
            # VLM setup
            if use_vlm:
                if use_mlx:
                    pipeline_options.do_picture_description = False
                else:
                    pipeline_options.do_picture_description = True
                    pipeline_options.picture_description_options = PictureDescriptionVlmOptions(
                        repo_id="HuggingFaceTB/SmolVLM-256M-Instruct",
                        prompt="Summarize what this image communicates in 2-3 sentences. Do NOT start with 'This image shows' or 'The image is'. Instead, directly state the content: what data is plotted, what concepts are illustrated, what relationships are shown, what the axes or labels represent. Write as factual notes, not as a description of a picture.",
                    )
            
            # Create converter with appropriate format options
            format_options = {
                InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)
            }
            
            converter = DocumentConverter(format_options=format_options)
            
            # Serialize Docling conversion to prevent MPS/Metal conflicts with VLM operations
            # Both Docling and MLX VLM use GPU (MPS), and concurrent access crashes Metal
            log.debug(f"[{input_path.name}] Waiting for GPU lock for Docling conversion...")
            with _MLX_VLM_LOCK:
                log.debug(f"[{input_path.name}] Acquired GPU lock, starting Docling conversion")
                with timer("Docling Conversion"):
                    conv_res = converter.convert(str(input_path))
            
            doc = conv_res.document
            
            # Run MLX VLM if needed
            if use_mlx and use_vlm:
                log.info(f"[{input_path.name}] Using MLX VLM model: {self.config.vlm_repo_id}")
                try:
                    with timer("VLM Annotation"):
                        self._annotate_pictures_with_vlm(doc, source_filename=input_path.name)
                except Exception as e:
                    log.error(f"[{input_path.name}] Error during MLX VLM processing: {e}")
            
            # Export markdown + images
            images_dir = output_dir / f"{doc_name}_images"
            images_dir.mkdir(parents=True, exist_ok=True)
            
            md_path = output_dir / f"{doc_name}.md"
            with timer("Markdown Export"):
                doc.save_as_markdown(
                    md_path,
                    image_mode=ImageRefMode.REFERENCED,
                    artifacts_dir=images_dir,
                )
            
            # Extract text chunks using Docling's chunker
            with timer("Chunking"):
                chunker = get_chunker(512)  # Use config value
                chunk_iter = chunker.chunk(dl_doc=doc)
                chunks = list(chunk_iter)
                
                text_chunks: list[TextChunkRecord] = []
                for i, chunk in enumerate(chunks):
                    enriched_text = chunker.contextualize(chunk=chunk)
                    page_numbers = sorted(
                        {
                            prov.page_no
                            for item in getattr(chunk.meta, "doc_items", [])
                            for prov in (getattr(item, "prov", []) or [])
                            if hasattr(prov, "page_no")
                        }
                    ) or None
                    
                    title = None
                    headings = getattr(chunk.meta, "headings", None)
                    if headings:
                        h0 = headings[0]
                        title = getattr(h0, "text", str(h0))
                    
                    text_chunks.append(TextChunkRecord(
                        id=i,
                        text=enriched_text,
                        raw_text=chunk.text,
                        source_file=input_path.name,
                        page_numbers=page_numbers,
                        title=title,
                    ))
            
            # Extract images
            with timer("Image Records"):
                image_records: list[ImageRecord] = []
                pictures = getattr(doc, "pictures", []) or []
                
                for idx, pic in enumerate(pictures):
                    if pic.image is None:
                        continue
                    
                    pil_img = pic.image.pil_image
                    image_uri = str(pic.image.uri) if pic.image.uri else None
                    image_path = Path(image_uri) if image_uri else None
                    
                    # Get caption and VLM descriptions
                    native_caption = pic.caption_text(doc=doc)
                    vlm_descriptions = [
                        getattr(ann, "text", "")
                        for ann in pic.annotations
                        if hasattr(ann, "text")
                    ]
                    
                    image_records.append(ImageRecord(
                        id=idx,
                        image=pil_img,
                        image_path=image_path,
                        caption=native_caption,
                        source_file=input_path.name,
                        metadata={"vlm_descriptions": vlm_descriptions},
                    ))
            
            # Build combined text_content with [TEXT]/[IMAGE] markers, interleaved by page
            text_content = _build_combined_content(text_chunks, image_records, pictures)
            
            return {
                "markdown_path": md_path,
                "images_dir": images_dir,
                "text_chunks": text_chunks,
                "images": image_records,
                "text_content": text_content,
            }
        
        # First attempt
        result = _run_conversion(enable_images=should_generate_images)

        # Retry with images if no text was extracted
        if not should_generate_images and len(result["text_chunks"]) == 0:
            log.warning(f"No text extracted from '{input_path.name}', retrying with OCR...")
            result = _run_conversion(enable_images=True)

        # Check for PDF metadata leak (pypdfium2 font decoding failure)
        if ext == ".pdf" and result["text_chunks"]:
            sample = " ".join(c.text for c in result["text_chunks"][:5])
            if _has_pdf_metadata_leak(sample):
                log.warning(
                    f"Detected raw PDF font metadata in extracted text for "
                    f"'{input_path.name}', falling back to PyMuPDF"
                )
                fallback_chunks = _extract_text_with_pymupdf(str(input_path))
                if fallback_chunks:
                    result["text_chunks"] = fallback_chunks
                    # Rebuild combined content; pass empty pictures list since
                    # image_records already have page info from the first pass
                    result["text_content"] = _build_combined_content(
                        fallback_chunks, result["images"], [],
                    )

        return result
    
    def _annotate_pictures_with_vlm(self, doc, source_filename: str = "unknown") -> None:
        """
        Annotate document pictures with MLX VLM captions.
        
        Args:
            doc: The Docling document object
            source_filename: Name of the source file being processed (for logging)
        """
        if not HAS_MLX:
            log.warning(f"[{source_filename}] MLX VLM not available - skipping picture annotation")
            return
        
        try:
            model, processor, config = get_mlx_vlm(self.config.vlm_repo_id)
        except Exception as e:
            log.error(f"[{source_filename}] Failed to load VLM model: {e}")
            return
        
        pictures = getattr(doc, "pictures", []) or []
        
        if not pictures:
            log.debug(f"[{source_filename}] No pictures to annotate")
            return
        
        log.info(f"[{source_filename}] Processing {len(pictures)} pictures with MLX VLM...")
        
        seen_hashes: set[int] = set()
        prompt_text = "Summarize what this image communicates in 2-3 sentences. Do NOT start with 'This image shows' or 'The image is'. Instead, directly state the content: what data is plotted, what concepts are illustrated, what relationships are shown, what the axes or labels represent. Write as factual notes, not as a description of a picture."
        processed_count = 0
        skipped_count = 0
        error_count = 0
        
        for pic_idx, pic in enumerate(pictures):
            if pic.image is None:
                skipped_count += 1
                continue
            
            pil_img = pic.image.pil_image
            w, h = pil_img.size
            
            # Skip very small images
            if w * h < 64 * 64:
                log.debug(f"[{source_filename}] Skipping small image {pic_idx + 1} ({w}x{h})")
                skipped_count += 1
                continue
            
            # Deduplicate
            try:
                img_bytes = pil_img.tobytes()
                img_hash = hash(img_bytes)
                if img_hash in seen_hashes:
                    skipped_count += 1
                    continue
                seen_hashes.add(img_hash)
            except Exception:
                pass
            
            # Retry logic for VLM generation
            max_retries = 2
            last_error = None
            
            for attempt in range(max_retries + 1):
                try:
                    formatted_prompt = apply_chat_template(
                        processor, config, prompt_text, num_images=1
                    )
                    
                    log.debug(f"[{source_filename}] Processing picture {pic_idx + 1}/{len(pictures)} ({w}x{h}), attempt {attempt + 1}")
                    
                    # Serialize GPU operations to prevent Metal command buffer race conditions
                    with _MLX_VLM_LOCK:
                        output = generate(
                            model, processor, formatted_prompt, [pil_img],
                            verbose=False, max_tokens=96, temp=0.0
                        )
                    
                    # Handle GenerationResult, dict, or string outputs
                    if hasattr(output, 'text') and output.text:
                        output_text = output.text
                    elif isinstance(output, dict):
                        output_text = output.get("text") or output.get("generated_text") or ""
                    elif isinstance(output, str):
                        output_text = output
                    else:
                        output_text = str(output) if output else ""
                    
                    output_text = output_text.strip()
                    
                    # Sanitize text to prevent string processing issues
                    output_text = _sanitize_text(output_text)
                    
                    if output_text:
                        if HAS_PICTURE_DESCRIPTION:
                            pic.annotations.append(PictureDescriptionData(
                                text=output_text,
                                provenance=f"mlx-vlm:{self.config.vlm_repo_id}"
                            ))
                            processed_count += 1
                        else:
                            log.warning(f"[{source_filename}] Cannot add annotation - PictureDescriptionData not available")
                        break  # Success, exit retry loop
                    else:
                        last_error = "Empty output from VLM"
                        if attempt < max_retries:
                            log.warning(f"[{source_filename}] Empty VLM output for picture {pic_idx + 1}, retrying...")
                            time.sleep(0.5)
                        
                except Exception as e:
                    last_error = str(e)
                    if attempt < max_retries:
                        log.warning(f"[{source_filename}] VLM error for picture {pic_idx + 1}, retrying: {e}")
                        time.sleep(0.5)
            else:
                # All retries exhausted
                error_count += 1
                log.error(f"[{source_filename}] Failed to process picture {pic_idx + 1}/{len(pictures)} after {max_retries + 1} attempts: {last_error}")
        
        log.info(
            f"[{source_filename}] VLM annotation complete: "
            f"{processed_count} processed, {skipped_count} skipped, {error_count} errors "
            f"(out of {len(pictures)} total)"
        )

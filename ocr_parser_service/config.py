"""
Configuration for the multi-format file parser and embedding system.

This module provides centralized configuration for:
- Supported file types and their categorization
- Embedding model settings with hot-swap support
- Processing options
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Literal


class FileCategory(Enum):
    """Categories of files supported by the parser."""
    TEXT = "text"           # .py, .js, .txt, .ts, .json, .md, .html, .css, etc.
    SPREADSHEET = "spreadsheet"  # .xlsx, .csv
    DOCUMENT = "document"   # .pdf, .docx, .pptx
    IMAGE = "image"         # .png, .jpeg, .jpg, .heic


class EmbeddingModelType(Enum):
    """Supported embedding model types."""
    SIGLIP2 = "siglip2"                 # Multimodal (text + images)
    TEXT_ONLY = "text_only"             # Text-only (sentence-transformers)


# File extension to category mapping
FILE_EXTENSION_MAP: dict[str, FileCategory] = {
    # Text/Code files
    ".py": FileCategory.TEXT,
    ".js": FileCategory.TEXT,
    ".ts": FileCategory.TEXT,
    ".jsx": FileCategory.TEXT,
    ".tsx": FileCategory.TEXT,
    ".txt": FileCategory.TEXT,
    ".md": FileCategory.TEXT,
    ".json": FileCategory.TEXT,
    ".html": FileCategory.TEXT,
    ".css": FileCategory.TEXT,
    ".scss": FileCategory.TEXT,
    ".yaml": FileCategory.TEXT,
    ".yml": FileCategory.TEXT,
    ".toml": FileCategory.TEXT,
    ".xml": FileCategory.TEXT,
    ".sh": FileCategory.TEXT,
    ".bash": FileCategory.TEXT,
    ".zsh": FileCategory.TEXT,
    ".c": FileCategory.TEXT,
    ".cpp": FileCategory.TEXT,
    ".h": FileCategory.TEXT,
    ".hpp": FileCategory.TEXT,
    ".java": FileCategory.TEXT,
    ".go": FileCategory.TEXT,
    ".rs": FileCategory.TEXT,
    ".rb": FileCategory.TEXT,
    ".php": FileCategory.TEXT,
    ".swift": FileCategory.TEXT,
    ".kt": FileCategory.TEXT,
    ".scala": FileCategory.TEXT,
    ".r": FileCategory.TEXT,
    ".sql": FileCategory.TEXT,
    ".lua": FileCategory.TEXT,
    ".pl": FileCategory.TEXT,
    ".pm": FileCategory.TEXT,
    ".ini": FileCategory.TEXT,
    ".cfg": FileCategory.TEXT,
    ".conf": FileCategory.TEXT,
    ".env": FileCategory.TEXT,
    ".gitignore": FileCategory.TEXT,
    ".dockerignore": FileCategory.TEXT,
    ".makefile": FileCategory.TEXT,
    
    # Spreadsheet files
    ".csv": FileCategory.SPREADSHEET,
    ".xlsx": FileCategory.SPREADSHEET,
    ".xls": FileCategory.SPREADSHEET,
    
    # Document files
    ".pdf": FileCategory.DOCUMENT,
    ".docx": FileCategory.DOCUMENT,
    ".doc": FileCategory.DOCUMENT,
    ".pptx": FileCategory.DOCUMENT,
    ".ppt": FileCategory.DOCUMENT,
    
    # Image files
    ".png": FileCategory.IMAGE,
    ".jpg": FileCategory.IMAGE,
    ".jpeg": FileCategory.IMAGE,
    ".heic": FileCategory.IMAGE,
    ".heif": FileCategory.IMAGE,
    ".webp": FileCategory.IMAGE,
    ".gif": FileCategory.IMAGE,
    ".bmp": FileCategory.IMAGE,
    ".tiff": FileCategory.IMAGE,
    ".tif": FileCategory.IMAGE,
}


@dataclass
class EmbeddingConfig:
    """Configuration for embedding generation."""
    
    model_type: EmbeddingModelType = EmbeddingModelType.SIGLIP2
    
    # Model IDs
    siglip2_model_id: str = "google/siglip2-base-patch16-224"
    text_only_model_id: str = "sentence-transformers/all-MiniLM-L6-v2"
    
    # Processing options
    include_images: bool = True
    batch_size_text: int = 32
    batch_size_images: int = 16
    
    # Chunking options
    max_chunk_chars: int = 256  # For simple text chunker
    max_chunk_tokens: int = 512  # For Docling HybridChunker
    
    @property
    def current_model_id(self) -> str:
        """Get the model ID for the current model type."""
        match self.model_type:
            case EmbeddingModelType.SIGLIP2:
                return self.siglip2_model_id
            case EmbeddingModelType.TEXT_ONLY:
                return self.text_only_model_id


@dataclass
class ProcessingConfig:
    """Configuration for file processing."""
    
    output_dir: str = "outputs"
    
    # Docling options
    use_vlm_for_pictures: bool = True
    # Note: SmolDocling is for DocTags extraction, SmolVLM is for image captioning
    vlm_repo_id: str = "mlx-community/SmolVLM-256M-Instruct-8bit"
    vlm_num_workers: int = 1
    
    # Image resolution scale for Docling
    image_resolution_scale: float = 2.0
    
    # Parallel processing
    max_workers: int = 2
    
    # Text file encoding
    text_encoding: str = "utf-8"
    text_encoding_errors: Literal["strict", "ignore", "replace"] = "ignore"


@dataclass 
class ParserConfig:
    """Combined configuration for the parser system."""
    
    embedding: EmbeddingConfig = field(default_factory=EmbeddingConfig)
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)
    
    def with_multimodal(self) -> "ParserConfig":
        """Return a copy configured for multimodal embedding."""
        config = ParserConfig(
            embedding=EmbeddingConfig(
                model_type=EmbeddingModelType.SIGLIP2,
                include_images=True,
            ),
            processing=self.processing,
        )
        return config
    
    def with_text_only(self) -> "ParserConfig":
        """Return a copy configured for text-only embedding."""
        config = ParserConfig(
            embedding=EmbeddingConfig(
                model_type=EmbeddingModelType.TEXT_ONLY,
                include_images=False,
            ),
            processing=self.processing,
        )
        return config


def get_file_category(file_path: str) -> FileCategory | None:
    """
    Determine the category of a file based on its extension.
    
    Args:
        file_path: Path to the file
        
    Returns:
        FileCategory or None if not supported
    """
    from pathlib import Path
    
    ext = Path(file_path).suffix.lower()
    return FILE_EXTENSION_MAP.get(ext)


def is_supported_file(file_path: str) -> bool:
    """Check if a file type is supported."""
    return get_file_category(file_path) is not None


def get_supported_extensions() -> list[str]:
    """Get a list of all supported file extensions."""
    return list(FILE_EXTENSION_MAP.keys())


def get_extensions_for_category(category: FileCategory) -> list[str]:
    """Get all extensions for a given category."""
    return [ext for ext, cat in FILE_EXTENSION_MAP.items() if cat == category]

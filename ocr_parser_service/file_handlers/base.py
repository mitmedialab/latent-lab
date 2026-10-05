"""
Base classes and data structures for file handlers.

This module defines the abstract interface that all file handlers must implement,
as well as common data structures for representing parsed content.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
import sys
from typing import Any

from PIL import Image

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig


@dataclass
class TextChunkRecord:
    """
    A chunk of text content ready for embedding.
    
    Attributes:
        id: Unique identifier within the document
        text: Context-enriched text (good for embeddings)
        raw_text: Original raw text
        source_file: Name of the source file
        page_numbers: List of page numbers (for documents), None for other types
        title: Section title if available
        metadata: Additional metadata
    """
    id: int
    text: str
    raw_text: str
    source_file: str
    page_numbers: list[int] | None = None
    title: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImageRecord:
    """
    A record representing an image for embedding.
    
    Attributes:
        id: Unique identifier
        image: PIL Image object (in-memory)
        image_path: Path to saved image file (if persisted)
        caption: Image caption if available
        source_file: Name of the source file
        metadata: Additional metadata (e.g., VLM descriptions)
    """
    id: int
    image: Image.Image
    image_path: Path | None = None
    caption: str | None = None
    source_file: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedContent:
    """
    Unified structure for parsed file content.
    
    This structure is the output of all file handlers, providing a consistent
    interface for the embedding system regardless of input file type.
    
    Attributes:
        source_file: Path to the original source file
        file_category: Category of the file (TEXT, SPREADSHEET, DOCUMENT, IMAGE)
        text_content: Full text content (for text-based files)
        text_chunks: List of text chunks ready for embedding
        images: List of images ready for embedding
        markdown_path: Path to exported markdown (for documents)
        images_dir: Path to exported images directory (for documents)
        metadata: Additional file-specific metadata
    """
    source_file: str
    file_category: FileCategory
    text_content: str | None = None
    text_chunks: list[TextChunkRecord] = field(default_factory=list)
    images: list[ImageRecord] = field(default_factory=list)
    markdown_path: Path | None = None
    images_dir: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    
    @property
    def has_text(self) -> bool:
        """Check if this content has text chunks."""
        return len(self.text_chunks) > 0
    
    @property
    def has_images(self) -> bool:
        """Check if this content has images."""
        return len(self.images) > 0
    
    def get_text_for_embedding(self) -> list[str]:
        """Get list of text strings ready for embedding."""
        return [chunk.text for chunk in self.text_chunks]
    
    def get_images_for_embedding(self) -> list[Image.Image]:
        """Get list of PIL Images ready for embedding."""
        return [img.image for img in self.images]


class FileHandler(ABC):
    """
    Abstract base class for file handlers.
    
    Each handler is responsible for processing files of a specific category
    and producing a ParsedContent object that can be used for embedding.
    """
    
    def __init__(self, config: ProcessingConfig | None = None):
        """
        Initialize the handler.
        
        Args:
            config: Processing configuration, uses defaults if None
        """
        self.config = config or ProcessingConfig()
    
    @property
    @abstractmethod
    def supported_extensions(self) -> list[str]:
        """List of file extensions this handler supports (e.g., ['.py', '.js'])."""
        ...
    
    @property
    @abstractmethod
    def file_category(self) -> FileCategory:
        """The file category this handler processes."""
        ...
    
    def can_handle(self, file_path: str | Path) -> bool:
        """
        Check if this handler can process the given file.
        
        Args:
            file_path: Path to the file
            
        Returns:
            True if this handler can process the file
        """
        ext = Path(file_path).suffix.lower()
        return ext in self.supported_extensions
    
    @abstractmethod
    def parse(self, file_path: str | Path, output_dir: str | Path | None = None) -> ParsedContent:
        """
        Parse a file and return structured content.
        
        Args:
            file_path: Path to the file to parse
            output_dir: Optional directory for output artifacts (e.g., images)
            
        Returns:
            ParsedContent object with parsed data
        """
        ...
    
    def chunk_text(
        self, 
        text: str, 
        source_file: str,
        max_chars: int = 256,
    ) -> list[TextChunkRecord]:
        """
        Chunk text into smaller pieces suitable for embedding.
        
        This is a simple paragraph-based chunker. Subclasses can override
        for more sophisticated chunking strategies.
        
        Args:
            text: Text to chunk
            source_file: Name of the source file
            max_chars: Maximum characters per chunk
            
        Returns:
            List of TextChunkRecord objects
        """
        import re
        
        # Split on blank lines into paragraphs
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        
        chunks: list[TextChunkRecord] = []
        current = ""
        chunk_id = 0
        
        for p in paragraphs:
            if len(current) + len(p) + 2 <= max_chars:
                current = f"{current}\n\n{p}" if current else p
            else:
                if current:
                    chunks.append(TextChunkRecord(
                        id=chunk_id,
                        text=current,
                        raw_text=current,
                        source_file=source_file,
                    ))
                    chunk_id += 1
                current = p
        
        if current:
            chunks.append(TextChunkRecord(
                id=chunk_id,
                text=current,
                raw_text=current,
                source_file=source_file,
            ))
        
        return chunks

"""
Handler for plain text and code files.

Supports: .py, .js, .ts, .txt, .md, .json, .html, .css, and many other text formats.
These files are read directly as text and chunked for embedding.
"""

import logging
from pathlib import Path
import sys

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig, get_extensions_for_category
from file_handlers.base import FileHandler, ParsedContent, TextChunkRecord

log = logging.getLogger(__name__)


class TextHandler(FileHandler):
    """
    Handler for plain text and code files.
    
    This handler reads files directly as text content and chunks them
    for embedding. It supports any text-based file format including
    source code, configuration files, and documentation.
    """
    
    def __init__(self, config: ProcessingConfig | None = None):
        super().__init__(config)
        self._extensions = get_extensions_for_category(FileCategory.TEXT)
    
    @property
    def supported_extensions(self) -> list[str]:
        return self._extensions
    
    @property
    def file_category(self) -> FileCategory:
        return FileCategory.TEXT
    
    def parse(
        self, 
        file_path: str | Path, 
        output_dir: str | Path | None = None,
    ) -> ParsedContent:
        """
        Parse a text file and return structured content.
        
        Args:
            file_path: Path to the text file
            output_dir: Not used for text files (no artifacts to save)
            
        Returns:
            ParsedContent with text chunks
        """
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        
        if not self.can_handle(file_path):
            raise ValueError(f"Unsupported file type: {file_path.suffix}")
        
        log.info(f"Processing text file: {file_path}")
        
        # Read file content
        try:
            text_content = file_path.read_text(
                encoding=self.config.text_encoding,
                errors=self.config.text_encoding_errors,
            )
        except Exception as e:
            log.error(f"Failed to read file {file_path}: {e}")
            raise
        
        # Get file extension for metadata
        file_ext = file_path.suffix.lower()
        
        # Chunk the text
        text_chunks = self._chunk_code_aware(
            text=text_content,
            source_file=file_path.name,
            file_ext=file_ext,
        )
        
        log.info(f"Created {len(text_chunks)} text chunks from {file_path.name}")
        
        return ParsedContent(
            source_file=str(file_path),
            file_category=FileCategory.TEXT,
            text_content=text_content,
            text_chunks=text_chunks,
            images=[],
            metadata={
                "file_extension": file_ext,
                "file_size_bytes": file_path.stat().st_size,
                "line_count": text_content.count("\n") + 1,
                "char_count": len(text_content),
            },
        )
    
    def _chunk_code_aware(
        self,
        text: str,
        source_file: str,
        file_ext: str,
        max_chars: int | None = None,
    ) -> list[TextChunkRecord]:
        """
        Chunk text with awareness of code structure.
        
        For code files, tries to preserve function/class boundaries.
        For regular text files, uses paragraph-based chunking.
        
        Args:
            text: Text content to chunk
            source_file: Name of the source file
            file_ext: File extension (e.g., '.py')
            max_chars: Maximum characters per chunk (uses config default if None)
            
        Returns:
            List of TextChunkRecord objects
        """
        import re
        
        max_chars = max_chars or 256  # Short chunks for embedding
        
        # Code file extensions that benefit from structure-aware chunking
        code_extensions = {
            ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", 
            ".h", ".hpp", ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".scala"
        }
        
        if file_ext in code_extensions:
            return self._chunk_code_by_structure(text, source_file, max_chars)
        else:
            return self.chunk_text(text, source_file, max_chars)
    
    def _chunk_code_by_structure(
        self,
        text: str,
        source_file: str,
        max_chars: int,
    ) -> list[TextChunkRecord]:
        """
        Chunk code by trying to preserve logical boundaries.
        
        Strategy:
        1. Split on double newlines (function/class boundaries)
        2. If chunks are too large, split on single newlines
        3. Pack small chunks together
        """
        import re
        
        # First, split on double newlines (logical boundaries)
        blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
        
        chunks: list[TextChunkRecord] = []
        current_chunk = ""
        chunk_id = 0
        
        for block in blocks:
            # If block alone is too large, split it further
            if len(block) > max_chars:
                # Save current chunk if exists
                if current_chunk:
                    chunks.append(TextChunkRecord(
                        id=chunk_id,
                        text=current_chunk,
                        raw_text=current_chunk,
                        source_file=source_file,
                    ))
                    chunk_id += 1
                    current_chunk = ""
                
                # Split large block by lines
                lines = block.split("\n")
                line_chunk = ""
                
                for line in lines:
                    if len(line_chunk) + len(line) + 1 <= max_chars:
                        line_chunk = f"{line_chunk}\n{line}" if line_chunk else line
                    else:
                        if line_chunk:
                            chunks.append(TextChunkRecord(
                                id=chunk_id,
                                text=line_chunk,
                                raw_text=line_chunk,
                                source_file=source_file,
                            ))
                            chunk_id += 1
                        line_chunk = line
                
                if line_chunk:
                    current_chunk = line_chunk
            else:
                # Try to pack with current chunk
                if len(current_chunk) + len(block) + 2 <= max_chars:
                    current_chunk = f"{current_chunk}\n\n{block}" if current_chunk else block
                else:
                    if current_chunk:
                        chunks.append(TextChunkRecord(
                            id=chunk_id,
                            text=current_chunk,
                            raw_text=current_chunk,
                            source_file=source_file,
                        ))
                        chunk_id += 1
                    current_chunk = block
        
        # Don't forget the last chunk
        if current_chunk:
            chunks.append(TextChunkRecord(
                id=chunk_id,
                text=current_chunk,
                raw_text=current_chunk,
                source_file=source_file,
            ))
        
        return chunks

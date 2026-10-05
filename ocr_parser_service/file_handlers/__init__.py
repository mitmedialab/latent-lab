"""
File handlers for different file types.

This module provides handlers for processing various file formats:
- TextHandler: Plain text and code files
- SpreadsheetHandler: CSV and Excel files
- DocumentHandler: PDF, DOCX, PPTX files (via Docling)
- ImageHandler: PNG, JPEG, HEIC images
"""

import sys
from pathlib import Path

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from file_handlers.base import FileHandler, ParsedContent, TextChunkRecord, ImageRecord
from file_handlers.text_handler import TextHandler
from file_handlers.spreadsheet_handler import SpreadsheetHandler
from file_handlers.document_handler import DocumentHandler
from file_handlers.image_handler import ImageHandler
from file_handlers.router import get_handler_for_file, process_file, discover_supported_files, get_file_info

__all__ = [
    "FileHandler",
    "ParsedContent", 
    "TextChunkRecord",
    "ImageRecord",
    "TextHandler",
    "SpreadsheetHandler",
    "DocumentHandler",
    "ImageHandler",
    "get_handler_for_file",
    "process_file",
    "discover_supported_files",
    "get_file_info",
]

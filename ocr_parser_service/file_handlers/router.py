"""
File routing module.

Routes files to the appropriate handler based on file extension.
"""

import logging
import sys
from pathlib import Path

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig, get_file_category
from file_handlers.base import FileHandler, ParsedContent
from .text_handler import TextHandler
from .spreadsheet_handler import SpreadsheetHandler
from .document_handler import DocumentHandler
from .image_handler import ImageHandler

log = logging.getLogger(__name__)


# Handler cache to avoid recreating handlers
_HANDLER_CACHE: dict[tuple[FileCategory, int], FileHandler] = {}


def get_handler(
    category: FileCategory,
    config: ProcessingConfig | None = None,
) -> FileHandler:
    """
    Get the appropriate handler for a file category.
    
    Args:
        category: The file category
        config: Processing configuration
        
    Returns:
        FileHandler instance for the category
    """
    config = config or ProcessingConfig()
    cache_key = (category, id(config))
    
    if cache_key in _HANDLER_CACHE:
        return _HANDLER_CACHE[cache_key]
    
    handler: FileHandler
    
    match category:
        case FileCategory.TEXT:
            handler = TextHandler(config)
        case FileCategory.SPREADSHEET:
            handler = SpreadsheetHandler(config)
        case FileCategory.DOCUMENT:
            handler = DocumentHandler(config)
        case FileCategory.IMAGE:
            handler = ImageHandler(config)
        case _:
            raise ValueError(f"Unknown file category: {category}")
    
    _HANDLER_CACHE[cache_key] = handler
    return handler


def get_handler_for_file(
    file_path: str | Path,
    config: ProcessingConfig | None = None,
) -> FileHandler | None:
    """
    Get the appropriate handler for a file based on its extension.
    
    Args:
        file_path: Path to the file
        config: Processing configuration
        
    Returns:
        FileHandler instance or None if file type is not supported
    """
    category = get_file_category(str(file_path))
    
    if category is None:
        log.warning(f"Unsupported file type: {Path(file_path).suffix}")
        return None
    
    return get_handler(category, config)


def process_file(
    file_path: str | Path,
    output_dir: str | Path | None = None,
    config: ProcessingConfig | None = None,
) -> ParsedContent:
    """
    Process a file and return parsed content.
    
    This is the main entry point for file processing. It automatically
    routes the file to the appropriate handler based on its extension.
    
    Args:
        file_path: Path to the file to process
        output_dir: Optional output directory for artifacts
        config: Processing configuration
        
    Returns:
        ParsedContent object
        
    Raises:
        ValueError: If file type is not supported
        FileNotFoundError: If file doesn't exist
    """
    file_path = Path(file_path)
    
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    
    handler = get_handler_for_file(file_path, config)
    
    if handler is None:
        raise ValueError(f"Unsupported file type: {file_path.suffix}")
    
    log.info(f"Processing {file_path.name} with {handler.__class__.__name__}")
    
    return handler.parse(file_path, output_dir)


def process_files_batch(
    file_paths: list[str | Path],
    output_dir: str | Path | None = None,
    config: ProcessingConfig | None = None,
    skip_errors: bool = True,
) -> list[ParsedContent]:
    """
    Process multiple files in batch.
    
    Args:
        file_paths: List of file paths to process
        output_dir: Optional output directory for artifacts
        config: Processing configuration
        skip_errors: If True, continue processing on errors; if False, raise
        
    Returns:
        List of ParsedContent objects (may be shorter than input if errors occurred)
    """
    results: list[ParsedContent] = []
    
    for file_path in file_paths:
        try:
            content = process_file(file_path, output_dir, config)
            results.append(content)
        except Exception as e:
            if skip_errors:
                log.error(f"Error processing {file_path}: {e}")
                continue
            else:
                raise
    
    return results


def discover_supported_files(
    directory: str | Path,
    recursive: bool = True,
    categories: list[FileCategory] | None = None,
) -> list[Path]:
    """
    Discover supported files in a directory.
    
    Args:
        directory: Directory to search
        recursive: If True, search recursively
        categories: Optional list of categories to include (default: all)
        
    Returns:
        List of supported file paths
    """
    directory = Path(directory)
    
    if not directory.is_dir():
        raise NotADirectoryError(f"Not a directory: {directory}")
    
    # Get all supported extensions
    from config import FILE_EXTENSION_MAP
    
    extensions: set[str] = set()
    for ext, cat in FILE_EXTENSION_MAP.items():
        if categories is None or cat in categories:
            extensions.add(ext)
    
    # Find files
    found_files: list[Path] = []
    
    if recursive:
        for path in directory.rglob("*"):
            if path.is_file() and path.suffix.lower() in extensions:
                found_files.append(path)
    else:
        for path in directory.iterdir():
            if path.is_file() and path.suffix.lower() in extensions:
                found_files.append(path)
    
    return sorted(found_files)


def get_file_info(file_path: str | Path) -> dict:
    """
    Get information about a file without processing it.
    
    Args:
        file_path: Path to the file
        
    Returns:
        Dictionary with file information
    """
    file_path = Path(file_path)
    
    category = get_file_category(str(file_path))
    
    info = {
        "path": str(file_path),
        "name": file_path.name,
        "extension": file_path.suffix.lower(),
        "category": category.value if category else None,
        "supported": category is not None,
        "exists": file_path.exists(),
    }
    
    if file_path.exists():
        stat = file_path.stat()
        info["size_bytes"] = stat.st_size
        info["modified_time"] = stat.st_mtime
    
    return info

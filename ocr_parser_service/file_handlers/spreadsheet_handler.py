"""
Handler for spreadsheet files.

Supports: .csv, .xlsx, .xls
These files are converted to CSV representation (in-memory) and chunked for embedding.
"""

import csv
import io
import logging
from pathlib import Path
import sys

# Ensure parent directory is in path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import FileCategory, ProcessingConfig, get_extensions_for_category
from file_handlers.base import FileHandler, ParsedContent, TextChunkRecord

log = logging.getLogger(__name__)


class SpreadsheetHandler(FileHandler):
    """
    Handler for spreadsheet files (CSV, Excel).
    
    Converts spreadsheet data to CSV text representation in-memory
    and chunks it for embedding. Supports multi-sheet Excel files
    by concatenating all sheets.
    """
    
    def __init__(self, config: ProcessingConfig | None = None):
        super().__init__(config)
        self._extensions = get_extensions_for_category(FileCategory.SPREADSHEET)
    
    @property
    def supported_extensions(self) -> list[str]:
        return self._extensions
    
    @property
    def file_category(self) -> FileCategory:
        return FileCategory.SPREADSHEET
    
    def parse(
        self, 
        file_path: str | Path, 
        output_dir: str | Path | None = None,
    ) -> ParsedContent:
        """
        Parse a spreadsheet file and return structured content.
        
        Args:
            file_path: Path to the spreadsheet file
            output_dir: Not used for spreadsheets (no artifacts to save)
            
        Returns:
            ParsedContent with text chunks from CSV representation
        """
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        
        if not self.can_handle(file_path):
            raise ValueError(f"Unsupported file type: {file_path.suffix}")
        
        log.info(f"Processing spreadsheet file: {file_path}")
        
        ext = file_path.suffix.lower()
        
        # Convert to CSV representation
        match ext:
            case ".csv":
                csv_content, metadata = self._parse_csv(file_path)
            case ".xlsx" | ".xls":
                csv_content, metadata = self._parse_excel(file_path)
            case _:
                raise ValueError(f"Unsupported spreadsheet format: {ext}")
        
        # Chunk the CSV content
        text_chunks = self._chunk_spreadsheet(
            csv_content=csv_content,
            source_file=file_path.name,
        )
        
        log.info(f"Created {len(text_chunks)} text chunks from {file_path.name}")
        
        return ParsedContent(
            source_file=str(file_path),
            file_category=FileCategory.SPREADSHEET,
            text_content=csv_content,
            text_chunks=text_chunks,
            images=[],
            metadata=metadata,
        )
    
    def _parse_csv(self, file_path: Path) -> tuple[str, dict]:
        """
        Parse a CSV file and return its content.
        
        Args:
            file_path: Path to the CSV file
            
        Returns:
            Tuple of (csv_content, metadata)
        """
        # Read CSV content
        csv_content = file_path.read_text(
            encoding=self.config.text_encoding,
            errors=self.config.text_encoding_errors,
        )
        
        # Count rows and columns
        reader = csv.reader(io.StringIO(csv_content))
        rows = list(reader)
        row_count = len(rows)
        col_count = max(len(row) for row in rows) if rows else 0
        
        # Get header if present
        header = rows[0] if rows else []
        
        metadata = {
            "file_extension": ".csv",
            "row_count": row_count,
            "column_count": col_count,
            "header": header,
            "file_size_bytes": file_path.stat().st_size,
        }
        
        return csv_content, metadata
    
    def _parse_excel(self, file_path: Path) -> tuple[str, dict]:
        """
        Parse an Excel file and convert to CSV representation.
        
        Supports multi-sheet Excel files by concatenating all sheets
        with sheet name headers.
        
        Args:
            file_path: Path to the Excel file
            
        Returns:
            Tuple of (csv_content, metadata)
        """
        try:
            import openpyxl
        except ImportError:
            log.error("openpyxl is required for Excel file support. Install with: pip install openpyxl")
            raise ImportError("openpyxl is required for Excel file support")
        
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        
        all_csv_parts: list[str] = []
        total_rows = 0
        max_cols = 0
        sheet_info: list[dict] = []
        
        for sheet_name in wb.sheetnames:
            sheet = wb[sheet_name]
            
            # Convert sheet to CSV
            output = io.StringIO()
            writer = csv.writer(output)
            
            # Add sheet header
            writer.writerow([f"=== Sheet: {sheet_name} ==="])
            
            row_count = 0
            col_count = 0
            
            for row in sheet.iter_rows(values_only=True):
                # Filter out completely empty rows
                if any(cell is not None for cell in row):
                    # Convert None to empty string
                    cleaned_row = [str(cell) if cell is not None else "" for cell in row]
                    writer.writerow(cleaned_row)
                    row_count += 1
                    col_count = max(col_count, len(cleaned_row))
            
            csv_part = output.getvalue()
            all_csv_parts.append(csv_part)
            
            total_rows += row_count
            max_cols = max(max_cols, col_count)
            
            sheet_info.append({
                "sheet_name": sheet_name,
                "row_count": row_count,
                "column_count": col_count,
            })
        
        wb.close()
        
        # Combine all sheets
        csv_content = "\n".join(all_csv_parts)
        
        metadata = {
            "file_extension": file_path.suffix.lower(),
            "total_row_count": total_rows,
            "max_column_count": max_cols,
            "sheet_count": len(wb.sheetnames),
            "sheets": sheet_info,
            "file_size_bytes": file_path.stat().st_size,
        }
        
        return csv_content, metadata
    
    def _chunk_spreadsheet(
        self,
        csv_content: str,
        source_file: str,
        max_rows_per_chunk: int = 10,
    ) -> list[TextChunkRecord]:
        """
        Chunk spreadsheet content by rows.
        
        Strategy:
        - Keep header row with each chunk
        - Group rows together up to max_rows_per_chunk
        - Preserve sheet separators
        
        Args:
            csv_content: CSV text content
            source_file: Name of the source file
            max_rows_per_chunk: Maximum data rows per chunk
            
        Returns:
            List of TextChunkRecord objects
        """
        lines = csv_content.strip().split("\n")
        
        if not lines:
            return []
        
        chunks: list[TextChunkRecord] = []
        chunk_id = 0
        current_header: str | None = None
        current_rows: list[str] = []
        
        for line in lines:
            # Check for sheet separator
            if line.startswith('"=== Sheet:') or line.startswith("=== Sheet:"):
                # Save current chunk if exists
                if current_rows:
                    chunk_text = self._build_chunk_text(current_header, current_rows)
                    chunks.append(TextChunkRecord(
                        id=chunk_id,
                        text=chunk_text,
                        raw_text=chunk_text,
                        source_file=source_file,
                    ))
                    chunk_id += 1
                    current_rows = []
                
                # Reset header for new sheet
                current_header = None
                continue
            
            # First non-separator line after sheet marker is the header
            if current_header is None:
                current_header = line
                continue
            
            # Add data row
            current_rows.append(line)
            
            # Check if we need to create a chunk
            if len(current_rows) >= max_rows_per_chunk:
                chunk_text = self._build_chunk_text(current_header, current_rows)
                chunks.append(TextChunkRecord(
                    id=chunk_id,
                    text=chunk_text,
                    raw_text=chunk_text,
                    source_file=source_file,
                ))
                chunk_id += 1
                current_rows = []
        
        # Don't forget the last chunk
        if current_rows:
            chunk_text = self._build_chunk_text(current_header, current_rows)
            chunks.append(TextChunkRecord(
                id=chunk_id,
                text=chunk_text,
                raw_text=chunk_text,
                source_file=source_file,
            ))
        
        return chunks
    
    def _build_chunk_text(
        self,
        header: str | None,
        rows: list[str],
    ) -> str:
        """Build chunk text from header and data rows."""
        if header:
            return f"{header}\n" + "\n".join(rows)
        return "\n".join(rows)

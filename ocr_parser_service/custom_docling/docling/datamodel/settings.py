import sys
from pathlib import Path
from typing import Annotated, Literal, Optional, Tuple

from pydantic import BaseModel, Field, PlainValidator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _validate_page_range(v: Tuple[int, int]) -> Tuple[int, int]:
    if v[0] < 1 or v[1] < v[0]:
        raise ValueError(
            "Invalid page range: start must be ≥ 1 and end must be ≥ start."
        )
    return v


PageRange = Annotated[Tuple[int, int], PlainValidator(_validate_page_range)]

DEFAULT_PAGE_RANGE: PageRange = (1, sys.maxsize)


class DocumentLimits(BaseModel):
    max_num_pages: int = sys.maxsize
    max_file_size: int = sys.maxsize
    page_range: PageRange = DEFAULT_PAGE_RANGE


class ThreadingSettings(BaseModel):
    """Settings for Python 3.14+ GIL-free threading optimizations."""
    
    # Auto-detect GIL state and optimize accordingly
    auto_optimize: bool = Field(
        default=True,
        description="Automatically optimize threading parameters based on GIL state"
    )
    
    # Task type hint for optimization (affects thread/batch scaling)
    task_type: Literal["cpu", "io", "mixed"] = Field(
        default="mixed",
        description="Workload type hint: 'cpu' for compute-bound, 'io' for I/O-bound, 'mixed' for both"
    )
    
    # Override worker count (None = auto-detect)
    worker_count_override: Optional[int] = Field(
        default=None,
        description="Override auto-detected worker count (set via DOCLING_WORKERS env var)"
    )
    
    # Override batch size multiplier (None = auto-detect based on GIL state)
    batch_size_multiplier: Optional[float] = Field(
        default=None,
        description="Override batch size multiplier (1.0 = no scaling)"
    )


class BatchConcurrencySettings(BaseModel):
    doc_batch_size: int = 1  # Number of documents processed in one batch. Should be >= doc_batch_concurrency
    doc_batch_concurrency: int = 1  # Number of parallel threads processing documents. Warning: Experimental! No benefit expected without free-threaded python.
    page_batch_size: int = 4  # Number of pages processed in one batch.
    page_batch_concurrency: int = 1  # Currently unused.
    elements_batch_size: int = (
        16  # Number of elements processed in one batch, in enrichment models.
    )
    
    # Threading optimizations for Python 3.14+
    threading: ThreadingSettings = Field(
        default_factory=ThreadingSettings,
        description="Advanced threading settings for GIL-free Python builds"
    )

    # To force models into single core: export OMP_NUM_THREADS=1


class DebugSettings(BaseModel):
    visualize_cells: bool = False
    visualize_ocr: bool = False
    visualize_layout: bool = False
    visualize_raw_layout: bool = False
    visualize_tables: bool = False

    profile_pipeline_timings: bool = False

    # Path used to output debug information.
    debug_output_path: str = str(Path.cwd() / "debug")


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOCLING_", env_nested_delimiter="_", env_nested_max_split=1
    )

    perf: BatchConcurrencySettings = BatchConcurrencySettings()
    debug: DebugSettings = DebugSettings()

    cache_dir: Path = Path.home() / ".cache" / "docling"
    artifacts_path: Optional[Path] = None


settings = AppSettings()

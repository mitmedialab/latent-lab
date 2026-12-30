"""
Parallel Processing System for LatentLab

This module provides parallel processing capabilities for dataset processing.
It manages multiple datasets concurrently and provides status tracking.
"""

import asyncio
import json
import os
import time
from typing import Dict, List, Optional, Set, Any, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from shared.utils.logging import get_logger
from shared.database import get_database, DatasetTable, Dataset
from algorithmic_mirror.algorithmic_preprocessing_pipeline import algorithmic_preprocessing_pipeline
from shared.email_tasks.main import send_success_email, send_error_email


# Import the main processing function from the new module
from dataset_processor import process_queue, send_progress_update

# Initialize logger
logger = get_logger()


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        logger.warning(f"{name} is not an integer; using {default}")
        return default


class ProcessorStatus(Enum):
    """Status of the processor"""
    IDLE = "idle"
    RUNNING = "running" 
    SHUTTING_DOWN = "shutting_down"
    ERROR = "error"


@dataclass
class ProcessingMetrics:
    """Metrics for monitoring processing performance"""
    total_datasets_processed: int = 0
    datasets_completed: int = 0
    datasets_failed: int = 0
    processing_times: List[float] = field(default_factory=list)
    start_time: Optional[datetime] = None
    
    def add_completion(self, processing_time: float, success: bool = True):
        """Record a dataset completion"""
        self.total_datasets_processed += 1
        if success:
            self.datasets_completed += 1
        else:
            self.datasets_failed += 1
        self.processing_times.append(processing_time)
    
    def get_average_processing_time(self) -> float:
        """Get average processing time in seconds"""
        return sum(self.processing_times) / len(self.processing_times) if self.processing_times else 0.0
    
    def get_success_rate(self) -> float:
        """Get success rate as percentage"""
        if self.total_datasets_processed == 0:
            return 0.0
        return (self.datasets_completed / self.total_datasets_processed) * 100


class ParallelDatasetProcessor:
    """
    Manages on-demand parallel processing of datasets with monitoring.
    """
    
    def __init__(self, websocket_notify_callback=None):
        """
        Initialize the parallel processor.

        Args:
            websocket_notify_callback: Callback function for websocket notifications
        """
        # Processing control
        self.status = ProcessorStatus.IDLE
        self.processing_tasks: Dict[int, asyncio.Task] = {}  # dataset_id -> task
        self.active_datasets: Set[int] = set()

        # Progress tracking
        self.dataset_progress: Dict[int, dict] = {}  # dataset_id -> progress_info

        # Monitoring
        self.metrics = ProcessingMetrics()
        self.websocket_notify_callback = websocket_notify_callback
        # (pending, paused) counts last logged by process_pending_datasets —
        # a capped backlog would otherwise log the same line every tick.
        self._last_queue_counts = None

    async def initialize(self):
        """Initialize resources needed for processing"""
        try:
            self.metrics.start_time = datetime.utcnow()
            logger.info("Processor initialization complete")
        except Exception as e:
            logger.error(f"Failed to initialize processor: {e}")
            self.status = ProcessorStatus.ERROR
            raise

    # Maximum number of crash-recovery cycles before a dataset is moved to "error"
    # instead of being re-queued for processing.  This prevents infinite restart
    # loops when a dataset consistently causes the server to crash (e.g. OOM).
    # LATENTLAB_MAX_CRASH_RECOVERIES overrides it (0 = never auto-resume).
    MAX_CRASH_RECOVERIES = _env_int("LATENTLAB_MAX_CRASH_RECOVERIES", 3)

    # How many datasets the poller runs at once (0 = no limit, the historical
    # behaviour). Each dataset is its own task with its own embedding / LLM
    # thread pools (and, for Algorithmic Mirror, its enrichment fetches), so
    # on a small box a backlog of pending datasets started all at once is an
    # OOM.
    # The rest stay 'pending' (oldest first) until a slot frees up.
    MAX_CONCURRENT_DATASETS = _env_int("LATENTLAB_MAX_CONCURRENT_DATASETS", 0)

    # Statuses a failed full build may still be in when the exception reaches
    # process_dataset_with_tracking. Left there, the poller (pending, paused)
    # or boot recovery (processing) would re-run it forever.
    _RETRYABLE_STATUSES = ("pending", "paused", "processing")

    async def recover_stuck_processing_datasets(self):
        """
        On startup, reset datasets stuck in 'processing' or 'updating' status back
        to their appropriate state. This handles the case where the server
        crashed/restarted mid-processing.

        - live_folder datasets → reset to 'complete' (watcher will re-detect changes)
        - all other datasets → reset to 'pending' (will be re-processed from scratch)
        - v2-engine datasets (ADR-069) → left untouched: their job DAG is
          durable in the job table, workers resume it after restart, and a
          'pending' flip would strand them (the pending poller skips v2)

        A crash-recovery counter is persisted in dataset.settings so that datasets
        which repeatedly crash the server are moved to 'error' after
        MAX_CRASH_RECOVERIES attempts, breaking the restart loop.
        """
        try:
            with next(get_database()) as session:
                dataset_table = DatasetTable()
                stuck = dataset_table.get_all_processing_records(session)
                # Also recover datasets stuck in "updating" status
                updating = (
                    session.query(Dataset)
                    .filter(Dataset.status == "updating")
                    .all()
                )
                stuck = list(stuck) + list(updating)

                if not stuck:
                    return

                for dataset in stuck:
                    if ((dataset.settings or {}).get("engine")) == "v2":
                        logger.info(
                            f"Dataset {dataset.id} is on the v2 engine; leaving "
                            f"status '{dataset.status}' for its job DAG to finish"
                        )
                        continue
                    if dataset.id in self.processing_tasks:
                        continue

                    old_status = dataset.status

                    # Track crash-recovery count in dataset.settings
                    settings = dict(dataset.settings) if dataset.settings else {}
                    recovery_count = settings.get("_crash_recovery_count", 0) + 1
                    settings["_crash_recovery_count"] = recovery_count

                    if recovery_count > self.MAX_CRASH_RECOVERIES:
                        new_status = "error"
                        logger.error(
                            f"Dataset {dataset.id} ({dataset.name}) has crashed "
                            f"{recovery_count} times — moving to 'error' to break "
                            f"restart loop. Reset status manually to retry."
                        )
                    elif dataset.data_type == "live_folder":
                        new_status = "complete"
                    else:
                        new_status = "pending"

                    dataset_table.update_record(
                        session, dataset,
                        status=new_status,
                        settings=settings,
                    )
                    logger.warning(
                        f"Recovered stuck dataset {dataset.id} ({dataset.name}): "
                        f"'{old_status}' → '{new_status}' "
                        f"(crash recovery #{recovery_count})"
                    )

                session.commit()
        except Exception as e:
            logger.error(f"Error recovering stuck datasets: {e}")

    async def process_dataset_with_tracking(self, dataset_id: int, new_files=None) -> bool:
        """
        Process a single dataset with tracking and error handling.
        
        Returns:
            bool: True if successful, False if failed
        """
        start_time = time.time()
        success = False
        # Set once the build itself is entered. A failure before that (a DB
        # blip on the first read, a WebSocket send error) leaves the status
        # alone, so the poller simply tries again.
        build_started = False
        preloaded_rows = None
        
        try:
            self.active_datasets.add(dataset_id)
            
            # Notify about starting processing
            if self.websocket_notify_callback:
                await self.websocket_notify_callback(json.dumps({
                    "type": "dataset_processing_start",
                    "dataset_id": dataset_id,
                    "active_count": len(self.active_datasets)
                }))
            
            logger.info(f"Starting dataset {dataset_id} ({len(self.active_datasets)} active)")
            
            # Get fresh database session for this task
            with next(get_database()) as session:
                dataset_table = DatasetTable()
                dataset = dataset_table.get_record_by_id(session, dataset_id)
                
                if not dataset:
                    logger.error(f"Dataset {dataset_id} not found")
                    return False
                
                # Redact columns whose contents are secrets-at-rest — these
                # get embedded in error emails, log shippers, and support
                # tickets if we print them verbatim.
                _REDACTED_COLUMNS = {
                    "api_key",
                    "password",
                    "auth_secret_ciphertext",
                    "auth_secret_name",  # legacy; pre-PAT-redesign rows
                    "webhook_secret",
                }
                logger.info("Entered dataset column inspection block:")
                for column in dataset.__table__.columns:
                    col_name = column.name
                    col_value = getattr(dataset, col_name)
                    if col_name in _REDACTED_COLUMNS:
                        col_value = "***" if col_value else None
                    logger.info(f"{col_name}: {col_value}")
                                    
                # Check if dataset is an Algorithmic Mirror Dataset in notes of the dataset table
                if dataset.notes and "algorithmic_mirror_dataset" in dataset.notes.lower():
                    #run preprocessing for Algorithmic Mirror Dataset
                    logger.info("PROCESSING ALGORITHMIC MIRROR DATASET")

                    # process_queue only flips the row to 'processing' once
                    # it starts; enrichment + harmonisation run before it.
                    # Flip it now, so a crash mid-enrichment is counted by
                    # boot recovery (MAX_CRASH_RECOVERIES) instead of the row
                    # sitting in 'pending' — where every boot re-runs it
                    # with no limit.
                    self._transition_status(
                        session, dataset_id, ("pending", "paused"), "processing"
                    )
                    build_started = True

                    # Enrichment + harmonisation can run for an hour on a
                    # real export; report each stage through the same
                    # channel the pipeline uses so the tile (HTTP
                    # /progress) and the WebSocket see it — and so the
                    # deletion guard in send_progress_update can stop a
                    # run whose dataset was deleted meanwhile.
                    async def report(step_key, fraction=None, message=None):
                        await send_progress_update(
                            dataset_id, step_key, self.websocket_notify_callback,
                            processor=self, fraction=fraction, message=message,
                        )

                    # The enriched rows go straight to the pipeline: reading
                    # them back from object storage right after the overwrite
                    # returned the cached raw export on GCS.
                    preloaded_rows = await algorithmic_preprocessing_pipeline(
                        sparse_dataset=dataset, report=report
                    )

                # Process the dataset using existing logic
                build_started = True
                await process_queue(
                    session, dataset, new_files, self.websocket_notify_callback,
                    processor=self, preloaded_rows=preloaded_rows,
                )
                success = True

                # Clear crash recovery counter on success
                settings = dict(dataset.settings) if dataset.settings else {}
                if settings.pop("_crash_recovery_count", None) is not None:
                    dataset_table.update_record(session, dataset, settings=settings)
                    session.commit()

                logger.info(f"Completed dataset {dataset_id}")
                # Send success email
                send_success_email(dataset.owner_email, dataset.slug, dataset.notes)

        except Exception as e:
            logger.error(f"Error processing dataset {dataset_id}: {e!r}")
            success = False
            if build_started and not new_files:
                self._mark_failed(dataset_id)
            # Send error email — but not when the failure is fallout from the
            # user deleting the dataset mid-processing (row already gone).
            try:
                with next(get_database()) as check_session:
                    still_exists = DatasetTable().get_record_by_id(
                        check_session, dataset_id
                    )
                if still_exists is not None:
                    send_error_email(still_exists.owner_email, still_exists.notes)
                else:
                    logger.info(
                        f"Dataset {dataset_id} no longer exists — skipping error email"
                    )
            except Exception as email_err:
                logger.error(f"Failed to send error email for dataset {dataset_id}: {email_err}")

        finally:
            # Clean up tracking
            processing_time = time.time() - start_time
            self.metrics.add_completion(processing_time, success)
            self.active_datasets.discard(dataset_id)

            # Clear progress tracking
            self.clear_dataset_progress(dataset_id)

            # Remove from active tasks
            if dataset_id in self.processing_tasks:
                del self.processing_tasks[dataset_id]
            
            # Notify about completion
            if self.websocket_notify_callback:
                await self.websocket_notify_callback(json.dumps({
                    "type": "dataset_processing_complete",
                    "dataset_id": dataset_id,
                    "success": success,
                    "processing_time": processing_time,
                    "active_count": len(self.active_datasets)
                }))
            
            status_text = "SUCCESS" if success else "FAILED"
            logger.info(
                f"Dataset {dataset_id} finished ({status_text}) "
                f"in {processing_time:.1f}s. Active: {len(self.active_datasets)}"
            )
        
        return success

    @staticmethod
    def _transition_status(session, dataset_id: int, from_statuses, to_status: str) -> bool:
        """Set ``to_status`` only if the row is still in one of
        ``from_statuses`` — one conditional UPDATE, so a DELETE that marked
        the row 'deleting' in the meantime always wins. Leaves any loaded ORM
        object untouched (no dirty attribute to flush over a later write)."""
        updated = (
            session.query(Dataset)
            .filter(Dataset.id == dataset_id, Dataset.status.in_(from_statuses))
            .update({Dataset.status: to_status}, synchronize_session=False)
        )
        session.commit()
        return bool(updated)

    def _mark_failed(self, dataset_id: int) -> None:
        """Move a failed full build to 'error' if nothing else did.

        process_queue sets 'error' itself, but an Algorithmic Mirror build
        can fail before process_queue starts (enrichment / harmonisation),
        and process_queue's own write can fail. Left 'pending', the poller
        re-ran such a dataset on its next tick, forever. 'error' is never
        auto-retried; the owner retries from the UI (/reprocess). Rows in
        any other status ('deleting', 'complete', 'error', 'updating') are
        left alone."""
        try:
            with next(get_database()) as session:
                if self._transition_status(
                    session, dataset_id, self._RETRYABLE_STATUSES, "error"
                ):
                    logger.warning(
                        f"Dataset {dataset_id} failed mid-build — marked 'error' "
                        f"so it is not re-run automatically"
                    )
        except Exception as e:
            logger.error(f"Could not mark dataset {dataset_id} as failed: {e!r}")

    async def submit_dataset_for_processing(self, dataset_id: int, new_files=None) -> bool:
        """
        Submit a dataset for on-demand parallel processing.
        
        Returns:
            bool: True if submitted successfully, False if already processing or error
        """
        if dataset_id in self.processing_tasks:
            return False
        
        # Create and track the processing task immediately
        task = asyncio.create_task(
            self.process_dataset_with_tracking(dataset_id, new_files)
        )
        self.processing_tasks[dataset_id] = task
        
        logger.info(f"Submitted dataset {dataset_id} for processing")
        return True
    
    async def process_pending_datasets(self) -> int:
        """
        Process all pending and paused datasets on-demand.
        
        Returns:
            int: Number of datasets submitted for processing
        """
        submitted_count = 0
        
        try:
            with next(get_database()) as session:
                dataset_table = DatasetTable()
                
                # Get pending and paused datasets
                # NOTE: Error datasets are NOT auto-retried to prevent infinite loops
                # Users can manually retry failed datasets from the UI
                paused_datasets = dataset_table.get_all_paused_records(session)
                pending_datasets = dataset_table.get_all_pending_records(session)
                
                # Only process pending and paused, not error
                all_datasets = paused_datasets + pending_datasets
                
                if not all_datasets:
                    self._last_queue_counts = None
                    return 0

                queue_counts = (len(pending_datasets), len(paused_datasets))
                if queue_counts != self._last_queue_counts:
                    self._last_queue_counts = queue_counts
                    logger.info(
                        f"Found {len(pending_datasets)} pending, {len(paused_datasets)} paused datasets to process"
                    )

                cap = self.MAX_CONCURRENT_DATASETS
                for dataset in all_datasets:
                    # Backend-redesign opt-in (ADR-069): v2 datasets are
                    # processed by the job-queue DAG, never by this pipeline.
                    if ((dataset.settings or {}).get("engine")) == "v2":
                        logger.debug(f"Dataset {dataset.id} uses the v2 engine, skipping legacy pipeline")
                        continue
                    if dataset.id in self.processing_tasks:
                        logger.debug(f"Dataset {dataset.id} already has active task, skipping")
                        continue
                    if dataset.id in self.active_datasets:
                        logger.debug(f"Dataset {dataset.id} already active, skipping")
                        continue
                    if cap and len(self.processing_tasks) >= cap:
                        logger.debug(
                            f"{len(self.processing_tasks)} datasets processing "
                            f"(LATENTLAB_MAX_CONCURRENT_DATASETS={cap}); the rest stay queued"
                        )
                        break

                    logger.info(f"Submitting dataset {dataset.id} (status={dataset.status}) for processing")
                    if await self.submit_dataset_for_processing(dataset.id):
                        submitted_count += 1
        
        except Exception as e:
            logger.error(f"Error processing pending datasets: {e!r}")

        return submitted_count

    async def wait_for_completion(self, timeout: Optional[float] = None):
        """Wait for all active processing tasks to complete.

        With ``timeout``, tasks still running after that many seconds are
        cancelled instead of waited on. The fatal-shutdown path passes one:
        a single wedged task used to keep a dead server alive indefinitely
        (its main loop gone, the container still "Up", nothing restarting it).
        """
        if not self.processing_tasks:
            return
        tasks = dict(self.processing_tasks)
        limit = f" (up to {timeout:.0f}s)" if timeout is not None else ""
        logger.info(f"Waiting for {len(tasks)} active tasks to complete{limit}...")
        _, pending = await asyncio.wait(tasks.values(), timeout=timeout)
        if pending:
            stuck = sorted(i for i, t in tasks.items() if t in pending)
            logger.error(f"Cancelling datasets {stuck}: still running after {timeout:.0f}s")
            for task in pending:
                task.cancel()
            await asyncio.wait(pending, timeout=5)
        self.processing_tasks.clear()
    
    def get_status_report(self) -> Dict:
        """Get current status and metrics"""
        return {
            "status": self.status.value,
            "active_datasets": len(self.active_datasets),
            "active_dataset_ids": list(self.active_datasets),
            "queued_tasks": len(self.processing_tasks),
            "metrics": {
                "total_processed": self.metrics.total_datasets_processed,
                "completed": self.metrics.datasets_completed,
                "failed": self.metrics.datasets_failed,
                "success_rate": self.metrics.get_success_rate(),
                "avg_processing_time": self.metrics.get_average_processing_time(),
                "uptime_seconds": (
                    (datetime.utcnow() - self.metrics.start_time).total_seconds()
                    if self.metrics.start_time else 0
                )
            }
        }

    def update_dataset_progress(self, dataset_id: int, progress_data: dict):
        """Update progress information for a dataset"""
        self.dataset_progress[dataset_id] = {
            **progress_data,
            "last_updated": datetime.utcnow().isoformat()
        }

    def get_dataset_progress(self, dataset_id: int) -> dict:
        """Get progress information for a specific dataset"""
        # Check if we have cached progress
        if dataset_id in self.dataset_progress:
            return self.dataset_progress[dataset_id]

        # If no cached progress, check database for dataset status
        try:
            with next(get_database()) as session:
                dataset_table = DatasetTable()
                dataset = dataset_table.get_record_by_id(session, dataset_id)

                if dataset:
                    # Return appropriate progress based on dataset status
                    if dataset.status == "complete":
                        return {
                            "step": 12,
                            "total_steps": 12,
                            "progress": 100,
                            "message": "Processing complete",
                            "status": "complete"
                        }
                    elif dataset.status == "error" or dataset.status == "failed":
                        return {
                            "step": 0,
                            "total_steps": 12,
                            "progress": 0,
                            "message": "Processing failed",
                            "status": "error"
                        }
        except Exception as e:
            logger.error(f"Error fetching dataset status for progress: {e!r}")

        # Default response for unknown/not found datasets
        return {
            "step": 0,
            "total_steps": 12,
            "progress": 0,
            "message": "No progress information available"
        }

    def clear_dataset_progress(self, dataset_id: int):
        """Mark dataset progress as completed but keep final state for client sync"""
        if dataset_id in self.dataset_progress:
            # Instead of deleting, mark as completed and keep for a short period
            # This ensures the frontend sees the 100% completion state
            current_progress = self.dataset_progress[dataset_id]
            self.dataset_progress[dataset_id] = {
                **current_progress,
                "completed": True,
                "last_updated": datetime.utcnow().isoformat()
            }
    
    async def shutdown(self, timeout: Optional[float] = None):
        """Gracefully shutdown the processor (see wait_for_completion for ``timeout``)."""
        logger.info("Shutting down processor...")
        self.status = ProcessorStatus.SHUTTING_DOWN

        # Wait for all tasks to complete
        await self.wait_for_completion(timeout=timeout)
        
        logger.info("Processor shutdown complete")
        
        # Log final metrics
        final_metrics = self.get_status_report()['metrics']
        logger.info(f"Final metrics - Processed: {final_metrics['total_processed']}, "
                   f"Success rate: {final_metrics['success_rate']:.1f}%, "
                   f"Avg time: {final_metrics['avg_processing_time']:.1f}s")


# Global processor instance
_processor_instance: Optional[ParallelDatasetProcessor] = None


def get_parallel_processor() -> ParallelDatasetProcessor:
    """Get or create the global parallel processor instance"""
    global _processor_instance
    if _processor_instance is None:
        _processor_instance = ParallelDatasetProcessor()
    return _processor_instance


async def initialize_parallel_processor(websocket_notify_callback=None) -> ParallelDatasetProcessor:
    """Initialize the global parallel processor"""
    global _processor_instance
    _processor_instance = ParallelDatasetProcessor(websocket_notify_callback=websocket_notify_callback)
    await _processor_instance.initialize()
    return _processor_instance 
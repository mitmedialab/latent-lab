import time
import logging
import json
import asyncio
from pathlib import Path
from typing import Optional
import aiohttp

from .models import BulkProcessingConfig, StatusTracker, APIRequest
from .rate_limiter import RateLimiter
from .utils import num_tokens_consumed_from_request
from .factory import get_ai_client
from ..utils.logging import get_logger

logger = get_logger()


class BulkProcessor:
    """Main class for handling bulk API requests."""
    
    def __init__(self, config: Optional[BulkProcessingConfig] = None):
        self.config = config or BulkProcessingConfig()
        self.logger = self._setup_logging()
        self.last_summary_time = 0  # For periodic status summaries
        
    def _setup_logging(self) -> logging.Logger:
        """Setup logging configuration."""
        logging.basicConfig(level=self.config.logging_level)
        logger = logging.getLogger(__name__)
        return logger

    async def process_requests_from_file(
        self,
        requests_filepath: str,
        save_filepath: str,
        provider=None,
    ):
        """Main method to process API requests from a file."""
        self.logger.info(f"Starting bulk processing from {requests_filepath}")

        # Validate inputs
        if not Path(requests_filepath).exists():
            raise FileNotFoundError(f"Request file not found: {requests_filepath}")

        # Use provided provider or fall back to default
        if provider is None:
            provider = get_ai_client()

        # Pre-flight: check if the AI provider is reachable before processing
        if hasattr(provider, 'check_health') and not provider.check_health():
            provider_name = getattr(provider, 'provider_name', 'unknown')
            raise ConnectionError(
                f"AI provider '{provider_name}' is not reachable. "
                f"Please ensure the service is running and accessible."
            )

        # Process requests with shared session
        # Use provider's timeout settings if available (e.g. Ollama needs 600s)
        request_timeout = getattr(provider, 'request_timeout', 300)
        connect_timeout = getattr(provider, 'connect_timeout', 30)
        session_timeout = aiohttp.ClientTimeout(
            total=request_timeout,
            connect=connect_timeout,
        )
        status_tracker = StatusTracker()
        async with aiohttp.ClientSession(timeout=session_timeout) as session:
            await self._process_requests(
                requests_filepath=requests_filepath,
                save_filepath=save_filepath,
                provider=provider,
                session=session,
                status_tracker=status_tracker,
            )
        
        status_tracker.log_summary(self.logger)
        
        return status_tracker

    async def _process_requests(
        self,
        requests_filepath: str,
        save_filepath: str,
        provider,
        session: aiohttp.ClientSession,
        status_tracker: StatusTracker,
    ):
        """Core request processing loop."""
        # Initialize trackers
        queue_of_requests_to_retry = asyncio.Queue()
        task_id_generator = self._task_id_generator()

        # Concurrency limit to cap in-flight requests (e.g. for Ollama)
        max_concurrent = self.config.max_concurrent_requests
        if max_concurrent > 0:
            self.logger.info(f"Concurrency limit: {max_concurrent} max in-flight requests")

        # Initialize capacity tracking
        rate_limiter = RateLimiter(
            self.config.max_requests_per_minute,
            self.config.max_tokens_per_minute
        )

        # Process requests
        with open(requests_filepath) as file:
            requests = file.__iter__()
            file_not_finished = True
            
            while True:
                # Update available capacity
                rate_limiter.update_capacity()
                
                # Process as many requests as capacity allows
                requests_processed_this_iteration = 0
                
                while True:  # Inner loop to process multiple requests per iteration
                    # Concurrency gate: don't submit if at the limit
                    if max_concurrent > 0 and status_tracker.num_tasks_in_progress >= max_concurrent:
                        break

                    next_request = None
                    newly_read = False

                    # Get next request (retry first, then from file)
                    if not queue_of_requests_to_retry.empty():
                        next_request = queue_of_requests_to_retry.get_nowait()
                        self.logger.debug(f"Retrying request {next_request.task_id}")
                    elif file_not_finished:
                        try:
                            request_json = json.loads(next(requests))
                            next_request = APIRequest(
                                task_id=next(task_id_generator),
                                request_json=request_json,
                                token_consumption=num_tokens_consumed_from_request(
                                    request_json, self.config.token_encoding_name
                                ),
                                attempts_left=self.config.max_attempts,
                                metadata=request_json.pop("metadata", None),
                            )
                            newly_read = True
                        except StopIteration:
                            file_not_finished = False

                    # If no request available, break inner loop
                    if not next_request:
                        break

                    # If no capacity available, put request back and break
                    if not rate_limiter.can_process_request(next_request.token_consumption):
                        queue_of_requests_to_retry.put_nowait(next_request)
                        break

                    # Process the request - track it now that we're actually submitting
                    if newly_read:
                        status_tracker.num_tasks_started += 1
                    status_tracker.num_tasks_in_progress += 1
                    rate_limiter.consume_capacity(1, next_request.token_consumption)
                    next_request.attempts_left -= 1

                    submission_time = time.time()
                    self.logger.debug(f"Submitting request #{next_request.task_id} at {submission_time:.3f}")

                    asyncio.create_task(
                        next_request.call_api(
                            provider=provider,
                            session=session,
                            retry_queue=queue_of_requests_to_retry,
                            save_filepath=save_filepath,
                            status_tracker=status_tracker,
                        )
                    )
                    
                    requests_processed_this_iteration += 1
                    
                    # Dynamic limit based on available capacity (but cap at reasonable number)
                    max_requests_per_iteration = min(500, max(100, int(rate_limiter.available_request_capacity)))
                    if requests_processed_this_iteration >= max_requests_per_iteration:
                        break

                # Check if all tasks are finished
                if status_tracker.num_tasks_in_progress == 0 and not file_not_finished and queue_of_requests_to_retry.empty():
                    break

                # Periodic summary log to show parallel processing status
                current_time = time.time()
                if current_time - self.last_summary_time >= 5.0:  # Every 5 seconds
                    self.logger.info(f"STATUS - Active: {status_tracker.num_tasks_in_progress}, Completed: {status_tracker.num_tasks_succeeded}, Failed: {status_tracker.num_tasks_failed}")
                    self.last_summary_time = current_time

                # Sleep briefly for concurrent tasks
                await asyncio.sleep(self.config.seconds_to_sleep_each_loop)

                # Handle rate limit cooldown
                await self._handle_rate_limit_cooldown(status_tracker)

    async def _handle_rate_limit_cooldown(self, status_tracker: StatusTracker):
        """Handle rate limit cooldown if necessary."""
        seconds_since_rate_limit_error = (
            time.time() - status_tracker.time_of_last_rate_limit_error
        )
        if seconds_since_rate_limit_error < self.config.seconds_to_pause_after_rate_limit_error:
            remaining_seconds_to_pause = (
                self.config.seconds_to_pause_after_rate_limit_error
                - seconds_since_rate_limit_error
            )
            await asyncio.sleep(remaining_seconds_to_pause)
            self.logger.warn(
                f"Pausing to cool down until {time.ctime(status_tracker.time_of_last_rate_limit_error + self.config.seconds_to_pause_after_rate_limit_error)}"
            )

    def _task_id_generator(self):
        """Generate integer IDs starting from 0."""
        task_id = 0
        while True:
            yield task_id
            task_id += 1 
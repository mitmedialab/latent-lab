import time
import logging
from dataclasses import dataclass, field


# Rate-limit failures are recoverable: the request itself is valid, the account
# is just over its per-minute quota. Providers word 429s very differently
# (Cohere: "past the per minute request limit"; OpenAI: "Rate limit reached"),
# so detect them broadly. When matched, the processor's cooldown engages and
# the request is retried instead of being written out as a failed result whose
# error string would later be mistaken for an embedding vector.
_RATE_LIMIT_MARKERS = (
    "rate limit",
    "429",
    "too many requests",
    "per minute request limit",
    "per-minute",
    "quota",
)


def _is_rate_limit_error(err) -> bool:
    s = str(err).lower()
    return any(marker in s for marker in _RATE_LIMIT_MARKERS)


# Upper bound on how many times a single request may be retried purely for
# rate-limit reasons, so a permanently-exhausted quota can't spin forever.
MAX_RATE_LIMIT_RETRIES = 30


@dataclass
class BulkProcessingConfig:
    """Configuration for bulk API processing."""
    max_requests_per_minute: float = 60
    max_tokens_per_minute: float = 90000
    token_encoding_name: str = "cl100k_base"
    max_attempts: int = 3
    max_concurrent_requests: int = 0  # 0 = unlimited; caps in-flight requests via semaphore
    seconds_to_pause_after_rate_limit_error: int = 15
    seconds_to_sleep_each_loop: float = 0.001
    logging_level: int = logging.INFO


@dataclass
class StatusTracker:
    """Stores metadata about the script's progress. Only one instance is created."""

    num_tasks_started: int = 0
    num_tasks_in_progress: int = 0  # script ends when this reaches 0
    num_tasks_succeeded: int = 0
    num_tasks_failed: int = 0
    num_rate_limit_errors: int = 0
    num_api_errors: int = 0  # excluding rate limit errors, counted above
    num_other_errors: int = 0
    time_of_last_rate_limit_error: int = 0  # used to cool off after hitting rate limits

    def log_summary(self, logger: logging.Logger):
        """Log a summary of the processing results."""
        logger.info(f"Tasks started: {self.num_tasks_started}")
        logger.info(f"Tasks succeeded: {self.num_tasks_succeeded}")
        logger.info(f"Tasks failed: {self.num_tasks_failed}")
        if self.num_rate_limit_errors > 0:
            logger.warning(f"Rate limit errors: {self.num_rate_limit_errors}")
        if self.num_api_errors > 0:
            logger.warning(f"API errors: {self.num_api_errors}")
        if self.num_other_errors > 0:
            logger.warning(f"Other errors: {self.num_other_errors}")


@dataclass
class APIRequest:
    """Stores an API request's inputs, outputs, and other metadata. Contains a method to make an API call."""

    task_id: int
    request_json: dict
    token_consumption: int
    attempts_left: int
    metadata: dict
    result: list = field(default_factory=list)
    rate_limit_retries: int = 0

    async def call_api(
        self,
        provider,
        session,
        retry_queue,
        save_filepath: str,
        status_tracker: StatusTracker,
    ):
        """Calls the AI API and handles response or failure."""
        from .utils import append_to_jsonl

        start_time = time.time()
        logging.debug(f"Request #{self.task_id} STARTING at {start_time:.3f}")

        error = None
        is_rate_limit = False
        try:
            response = await self._call_ai_api(provider, session)

            # Prepare the data for saving
            data = (
                [self.request_json, response, self.metadata]
                if self.metadata
                else [self.request_json, response]
            )
            append_to_jsonl(data, save_filepath)  # Save results
            status_tracker.num_tasks_in_progress -= 1
            status_tracker.num_tasks_succeeded += 1
            
            end_time = time.time()
            duration = end_time - start_time
            logging.debug(f"Request #{self.task_id} COMPLETED at {end_time:.3f} (took {duration:.3f}s) - Active: {status_tracker.num_tasks_in_progress}")

        except Exception as e:
            # Handle failure and potential retries
            end_time = time.time()
            duration = end_time - start_time
            logging.debug(f"Request #{self.task_id} FAILED at {end_time:.3f} (took {duration:.3f}s) with Exception {e}")
            logging.warning(f"Request #{self.task_id} FAILED with Exception {e}")
            status_tracker.num_other_errors += 1
            error = e
            if _is_rate_limit_error(e):
                is_rate_limit = True
                status_tracker.time_of_last_rate_limit_error = time.time()
                status_tracker.num_rate_limit_errors += 1
                status_tracker.num_api_errors -= 1  # Adjusted because rate limits are counted separately

        if error:
            self.result.append(error)
            # Always decrement - this task is no longer running
            status_tracker.num_tasks_in_progress -= 1
            # A rate-limit failure is not this request's fault. Refund the
            # attempt (bounded) so it retries after the processor's cooldown
            # rather than exhausting its budget and being written out with its
            # error string in the result slot — which the topic-embedding
            # consumer would otherwise store as a "vector" and crash the reducer.
            if is_rate_limit and self.rate_limit_retries < MAX_RATE_LIMIT_RETRIES:
                self.rate_limit_retries += 1
                self.attempts_left += 1
            if self.attempts_left > 0:
                retry_queue.put_nowait(self)
                logging.debug(
                    f"Retrying request #{self.task_id} (Attempts left: {self.attempts_left})"
                )
            else:
                logging.error(
                    f"Request {self.request_json} failed after all attempts. Saving errors: {self.result}"
                )
                data = (
                    [self.request_json, [str(e) for e in self.result], self.metadata]
                    if self.metadata
                    else [self.request_json, [str(e) for e in self.result]]
                )
                append_to_jsonl(data, save_filepath)  # Save error details
                status_tracker.num_tasks_failed += 1

    async def _call_ai_api(self, provider, session):
        """Handle AI API calls using the provider."""
        embedding_type = self.request_json.get("embedding_type")
        
        if embedding_type == "image":
            # Vision embedding request - use vision client
            from ..vision_client import get_image_embedding_response_async
            response = await get_image_embedding_response_async(
                image_input=self.request_json["image_input"],
                model=self.request_json["model"],
                **{k: v for k, v in self.request_json.items() if k not in ("model", "image_input", "embedding_type")}
            )
            return response
        elif embedding_type == "text" or ("input" in self.request_json and "messages" not in self.request_json):
            # Text embeddings request
            response = await provider.embedding_async(
                input=self.request_json["input"],
                model=self.request_json["model"],
                session=session,
                **{k: v for k, v in self.request_json.items() if k not in ("model", "input", "embedding_type")}
            )
            return response
        else:
            # Chat completion request
            messages = self.request_json.get("messages")
            if not messages and "prompt" in self.request_json:
                # Handle legacy prompt format
                messages = [{"role": "user", "content": self.request_json["prompt"]}]
            
            response = await provider.chat_completion_async(
                model=self.request_json["model"],
                messages=messages,
                session=session,
                **{k: v for k, v in self.request_json.items() if k not in ("model", "messages", "prompt")}
            )
            return response 
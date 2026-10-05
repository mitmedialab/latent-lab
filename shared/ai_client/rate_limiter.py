import time


class RateLimiter:
    """Handles rate limiting for API requests."""
    
    def __init__(self, max_requests_per_minute: float, max_tokens_per_minute: float):
        self.max_requests_per_minute = max_requests_per_minute
        self.max_tokens_per_minute = max_tokens_per_minute
        self.available_request_capacity = max_requests_per_minute
        self.available_token_capacity = max_tokens_per_minute
        self.last_update_time = time.time()
    
    def update_capacity(self):
        """Update available capacity based on time passed."""
        current_time = time.time()
        seconds_since_update = current_time - self.last_update_time
        
        self.available_request_capacity = min(
            self.available_request_capacity
            + self.max_requests_per_minute * seconds_since_update / 60.0,
            self.max_requests_per_minute,
        )
        self.available_token_capacity = min(
            self.available_token_capacity
            + self.max_tokens_per_minute * seconds_since_update / 60.0,
            self.max_tokens_per_minute,
        )
        self.last_update_time = current_time
    
    def can_process_request(self, token_consumption: int) -> bool:
        """Check if there's enough capacity for a request.

        If a single request exceeds max_tokens_per_minute, allow it through
        once capacity is fully refilled to avoid permanent deadlock.
        """
        if self.available_request_capacity < 1:
            return False
        if token_consumption > self.max_tokens_per_minute:
            # Oversized request: allow when capacity is fully refilled
            return self.available_token_capacity >= self.max_tokens_per_minute
        return self.available_token_capacity >= token_consumption
    
    def consume_capacity(self, requests: int, tokens: int):
        """Consume capacity for a request."""
        self.available_request_capacity -= requests
        self.available_token_capacity -= tokens 